"""控制台只读视图：报告、实时进度、按样本聚合的下钻。

分数口径全部来自 aggregation.load_task_scores，与报告、门禁保持一致。
hold-out 数据集只返回分数与标记，不返回输入、参考答案与模型输出。
"""
import asyncio
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.aggregation import load_task_scores
from app.api.console_schemas import ProgressView, ReportView, SampleDetail, SampleList, TaskSlices
from app.db import get_db
from app.models import Dataset, DatasetVersion, EvalResult, EvalTask, Generation, Report, Sample
from app.sampling import count_planned_samples
from app.slicing import group, load_tags, matches, tag_keys
from app.stats import bootstrap_ci
from app.security import require_token

router = APIRouter(prefix="/eval-tasks", tags=["eval-tasks"], dependencies=[Depends(require_token)])

HIGH_VARIANCE_RANGE = 0.3  # 与 worker 报告中的高方差口径一致
FLAGS = ("veto", "grader_error", "gen_failed", "missing", "high_variance")
Flag = Literal["veto", "grader_error", "gen_failed", "missing", "high_variance"]


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


async def _get_task(db: AsyncSession, task_id: str) -> EvalTask:
    task = await db.get(EvalTask, task_id)
    if task is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    return task


async def _is_holdout(db: AsyncSession, task: EvalTask) -> bool:
    ver = await db.get(DatasetVersion, task.dataset_version_id)
    ds = await db.get(Dataset, ver.dataset_id) if ver else None
    return bool(ds and ds.is_holdout)


def _graders(task: EvalTask) -> list[dict]:
    return [{"id": g["grader_id"], "name": g["name"], "type": g["type"],
             "version": g["version"], "weight": g.get("weight", 1.0)}
            for g in task.config_snapshot.get("graders", [])]


def _preview(sample_input: dict, limit: int = 140) -> str:
    if "messages" in sample_input and sample_input["messages"]:
        text = str(sample_input["messages"][-1].get("content", ""))
    else:
        text = str(sample_input.get("question", sample_input))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _histogram(values: list[float], bins: int = 10) -> list[dict]:
    counts = [0] * bins
    for v in values:
        counts[min(int(v * bins), bins - 1)] += 1
    return [{"lo": round(i / bins, 2), "hi": round((i + 1) / bins, 2), "count": c}
            for i, c in enumerate(counts)]


# ---------------- 报告 ----------------

@router.get("/{task_id}/report", response_model=ReportView)
async def get_report(task_id: str, db: AsyncSession = Depends(get_db)):
    """任务报告：落库的指标 + 现算的样本分数分布。任务未完成时 metrics 为 null。"""
    task = await _get_task(db, task_id)
    report = (await db.execute(select(Report).where(Report.task_id == task_id)
                               .order_by(Report.created_at.desc()))).scalars().first()
    histogram = None
    rate_limited = 0
    flag_counts = None
    if report is not None:
        scores = await load_task_scores(db, task)
        histogram = _histogram(list(scores["per_sample"].values()))
        rate_limited = len(scores["rate_limited_runs"])
        summary = _summarize(scores)
        # 按“涉及的样本数”计数，与样本页按标记筛选出的数量一致
        flag_counts = {f: sum(1 for i in summary.values() if f in i["flags"]) for f in FLAGS}
    snap = task.config_snapshot
    return {
        "task_id": task.id,
        "status": task.status,
        "metrics": report.metrics if report else None,
        "generated_at": report.created_at.isoformat() if report else None,
        "histogram": histogram,
        "flag_counts": flag_counts,
        "rate_limited_runs": rate_limited,
        "graders": _graders(task),
        "snapshot": {
            "dataset_id": snap.get("dataset_id"),
            "dataset_version": snap.get("dataset_version"),
            "tier": snap.get("tier"), "n_runs": snap.get("n_runs"),
            "endpoint": {k: snap["endpoint"].get(k) for k in ("id", "name", "model", "params")},
            "judge_endpoint": ({k: snap["judge_endpoint"].get(k) for k in ("id", "name", "model")}
                               if snap.get("judge_endpoint") else None),
            "budget_tokens": snap.get("budget_tokens"),
            "created_at": snap.get("created_at"),
        },
        "holdout": await _is_holdout(db, task),
    }


# ---------------- 进度 ----------------

@router.get("/{task_id}/progress", response_model=ProgressView)
async def get_progress(task_id: str, db: AsyncSession = Depends(get_db)):
    """按数据库记录实时计算进度（不依赖 Redis 计数，worker 重放也不会算错）。"""
    task = await _get_task(db, task_id)
    snap = task.config_snapshot
    gen_source = task.generation_source_id or task.id

    if task.generation_source_id:  # 重评分任务：没有生成阶段
        gen_done = gen_total = (await db.execute(
            select(func.count()).select_from(Generation)
            .where(Generation.task_id == gen_source))).scalar_one()
    else:
        gen_total = await count_planned_samples(db, snap) * snap["n_runs"]
        gen_done = (await db.execute(select(func.count()).select_from(Generation)
                                     .where(Generation.task_id == gen_source))).scalar_one()
    score_total = (await db.execute(
        select(func.count()).select_from(Generation)
        .where(Generation.task_id == gen_source, Generation.error == ""))).scalar_one()
    score_done = (await db.execute(
        select(func.count(func.distinct(EvalResult.generation_id)))
        .where(EvalResult.task_id == task.id))).scalar_one()
    return {"task_id": task.id, "status": task.status, "phase": task.phase,
            "generation": {"done": gen_done, "total": gen_total},
            "scoring": {"done": score_done, "total": score_total}}


# ---------------- 逐样本下钻 ----------------

def _summarize(scores: dict) -> dict[str, dict]:
    """把评分明细汇总成每个样本一行：总分、各评分器均分、问题标记。"""
    rows_by_sample: dict[str, list] = defaultdict(list)
    for row in scores["result_rows"]:
        rows_by_sample[row[0]].append(row)
    sample_ids = (set(rows_by_sample) | {s for s, _ in scores["failed_runs"]}
                  | set(scores["missing"]) | set(scores["per_sample"]))
    failed = defaultdict(int)
    for sid, _run in scores["failed_runs"]:
        failed[sid] += 1

    out: dict[str, dict] = {}
    for sid in sample_ids:
        per_grader: dict[str, list[float]] = defaultdict(list)
        flags: set[str] = set()
        runs = set()
        for _sid, run, gid, gtype, score, passed, err in rows_by_sample.get(sid, []):
            runs.add(run)
            if err:
                flags.add("grader_error")
                continue
            per_grader[gid].append(score)
            if gtype == "rule" and not passed:
                flags.add("veto")
        if failed[sid]:
            flags.add("gen_failed")
        if scores["missing"].get(sid):
            flags.add("missing")
        if any(len(v) > 1 and max(v) - min(v) > HIGH_VARIANCE_RANGE for v in per_grader.values()):
            flags.add("high_variance")
        out[sid] = {
            "sample_id": sid,
            "score": scores["per_sample"].get(sid),
            "runs": len(runs) + failed[sid],
            "grader_scores": {gid: sum(v) / len(v) for gid, v in per_grader.items()},
            "flags": sorted(flags),
        }
    return out


@router.get("/{task_id}/samples", response_model=SampleList)
async def list_samples(task_id: str,
                       sort: Literal["score_asc", "score_desc"] = "score_asc",
                       min_score: float | None = Query(default=None, ge=0, le=1),
                       max_score: float | None = Query(default=None, ge=0, le=1),
                       flag: list[Flag] | None = Query(default=None),
                       grader_id: str | None = None,
                       tag: str | None = None,
                       tag_value: str | None = None,
                       offset: int = Query(default=0, ge=0),
                       limit: int = Query(default=50, ge=1, le=200),
                       db: AsyncSession = Depends(get_db)):
    """每个样本一行：总分、各评分器分数、问题标记。默认低分在前，方便直接看 badcase。

    flag 多选时取并集（命中任一标记即返回）；grader_id 给定时按该评分器分数排序与筛选。
    tag 给定时只看该标签取值为 tag_value 的样本；tag_value 为空表示「未标注」。
    没有分数的样本（全部轮次缺失）排在最后。
    """
    task = await _get_task(db, task_id)
    holdout = await _is_holdout(db, task)
    summary = _summarize(await load_task_scores(db, task))

    def key_score(item: dict) -> float | None:
        return item["grader_scores"].get(grader_id) if grader_id else item["score"]

    items = list(summary.values())
    if min_score is not None:
        items = [i for i in items if key_score(i) is not None and key_score(i) >= min_score]
    if max_score is not None:
        items = [i for i in items if key_score(i) is not None and key_score(i) <= max_score]
    if tag:
        tags = await load_tags(db, [i["sample_id"] for i in items])
        items = [i for i in items if matches(tags.get(i["sample_id"]), tag, tag_value or None)]
    if flag:
        wanted = set(flag)
        items = [i for i in items if wanted & set(i["flags"])]
    desc = sort == "score_desc"
    items.sort(key=lambda i: (key_score(i) is None,
                              -(key_score(i) or 0) if desc else (key_score(i) or 0),
                              i["sample_id"]))
    page = items[offset:offset + limit]

    if page and not holdout:
        samples = {s.id: s for s in (await db.execute(
            select(Sample).where(Sample.id.in_([i["sample_id"] for i in page])))).scalars()}
        for item in page:
            s = samples.get(item["sample_id"])
            item["preview"] = _preview(s.input) if s else ""
    counts = {f: sum(1 for i in summary.values() if f in i["flags"]) for f in FLAGS}
    return {"total": len(items), "offset": offset, "limit": limit, "items": page,
            "graders": _graders(task), "flag_counts": counts, "holdout": holdout}


@router.get("/{task_id}/samples/{sample_id}", response_model=SampleDetail)
async def get_sample(task_id: str, sample_id: str, db: AsyncSession = Depends(get_db)):
    """单个样本的完整证据：输入、参考答案、每轮输出与各评分器的分数和理由。"""
    task = await _get_task(db, task_id)
    holdout = await _is_holdout(db, task)
    sample = await db.get(Sample, sample_id)
    if sample is None or sample.version_id != task.dataset_version_id:
        _err(404, "SAMPLE_NOT_FOUND", "该任务中没有这个样本")
    gen_source = task.generation_source_id or task.id
    gens = (await db.execute(select(Generation).where(
        Generation.task_id == gen_source, Generation.sample_id == sample_id)
        .order_by(Generation.run_index))).scalars().all()
    results = (await db.execute(select(EvalResult).where(
        EvalResult.task_id == task.id,
        EvalResult.generation_id.in_([g.id for g in gens])))).scalars().all() if gens else []
    by_gen: dict[str, list[EvalResult]] = defaultdict(list)
    for r in results:
        by_gen[r.generation_id].append(r)

    async def output_of(g: Generation) -> str | None:
        if holdout or not g.raw_output_uri:
            return None
        try:
            return await storage.get_text(storage.key_from_uri(g.raw_output_uri))
        except Exception:  # 对象存储里丢了单个文件不应让整页报错
            return None

    outputs = await asyncio.gather(*(output_of(g) for g in gens))
    grader_meta = {g["id"]: g for g in _graders(task)}
    scores = await load_task_scores(db, task, sample_ids=[sample.id])
    return {
        "sample_id": sample.id,
        "score": scores["per_sample"].get(sample.id),
        "holdout": holdout,
        "input": None if holdout else sample.input,
        "reference": None if holdout else sample.reference,
        "tags": sample.tags,
        "runs": [{
            "run_index": g.run_index,
            "output": out,
            "generation_error": g.error or None,
            "tokens_used": g.tokens_used, "latency_ms": g.latency_ms,
            "system_fingerprint": g.system_fingerprint or None,
            "served_model_version": g.served_model_version or None,
            "results": [{
                "grader_id": r.grader_id,
                "grader_name": grader_meta.get(r.grader_id, {}).get("name", r.grader_id),
                "grader_type": grader_meta.get(r.grader_id, {}).get("type", ""),
                "grader_version": r.grader_version,
                "score": r.score, "passed": r.passed, "error": r.error or None,
                "detail": r.detail,
            } for r in sorted(by_gen.get(g.id, []),
                              key=lambda r: list(grader_meta).index(r.grader_id)
                              if r.grader_id in grader_meta else 99)],
        } for g, out in zip(gens, outputs)],
    }


# ---------------- 按标签切片 ----------------

def slice_stats(per_sample: dict[str, float], tags: dict[str, dict], tag: str) -> tuple[list[dict], int]:
    groups, omitted = group(tags, tag, list(per_sample))
    return [{"value": v, **bootstrap_ci([per_sample[s] for s in sids])} for v, sids in groups], omitted


@router.get("/{task_id}/slices", response_model=TaskSlices)
async def get_slices(task_id: str, tag: str | None = None, db: AsyncSession = Depends(get_db)):
    """按样本标签分组的总分区间。tag 不给时取标注样本最多的标签；没有任何标签时 slices 为空。"""
    task = await _get_task(db, task_id)
    per_sample = (await load_task_scores(db, task))["per_sample"]
    tags = await load_tags(db, per_sample)
    keys = tag_keys(tags)
    if tag is None and keys:
        tag = keys[0]["key"]
    slices, omitted = (await asyncio.to_thread(slice_stats, per_sample, tags, tag)) if tag else ([], 0)
    return {"tags": keys, "tag": tag, "slices": slices, "omitted_values": omitted}
