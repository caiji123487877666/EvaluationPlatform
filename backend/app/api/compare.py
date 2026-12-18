"""多任务横向对比：强制同一数据集版本，输出均值±CI 与配对显著性结论。

锚点是 task_ids 里的第一个任务。所有数字只用「每个任务都有分数」的共同样本计算，
因此总分可能与单任务报告略有差异（报告用该任务的全部样本）。
"""
import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.baselines import _sample_scores
from app.api.console_schemas import CompareSampleList, CompareSlices, CompareView
from app.api.task_insights import _is_holdout, _preview
from app.db import get_db
from app.models import EvalTask, Sample
from app.security import require_token
from app.slicing import group, load_tags, tag_keys
from app.stats import bootstrap_ci, paired_bootstrap

router = APIRouter(prefix="/compare", tags=["compare"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


def _rounded(stats: dict) -> dict:
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in stats.items()}


def _verdict(comp: dict) -> str:
    """差值区间不含 0 才下结论。用未取整的区间判断，避免边界值被四舍五入成 0。"""
    if comp["ci_low"] > 0:
        return "better"
    if comp["ci_high"] < 0:
        return "worse"
    return "inconclusive"


async def _load(db: AsyncSession, task_ids: str
                ) -> tuple[list[EvalTask], dict[str, dict[str, float]], list[str]]:
    """校验并取分：返回 (任务列表, {task_id: {sample_id: 分数}}, 共同样本 id)。"""
    ids = list(dict.fromkeys(t.strip() for t in task_ids.split(",") if t.strip()))
    if len(ids) < 2:
        _err(422, "NEED_TWO_TASKS", "至少传入 2 个不同的 task_id")

    tasks = [(await db.get(EvalTask, tid)) for tid in ids]
    if any(t is None for t in tasks):
        _err(404, "TASK_NOT_FOUND", "存在无效 task_id")
    if any(t.status != "done" for t in tasks):
        _err(409, "TASK_NOT_DONE", "存在未完成的任务，不能拿部分结果做对比")
    if len({t.dataset_version_id for t in tasks}) > 1:
        _err(422, "VERSION_MISMATCH", "对比任务必须基于同一数据集版本")

    per_task = {t.id: await _sample_scores(db, t) for t in tasks}
    common = sorted(set.intersection(*[set(v) for v in per_task.values()]))
    return tasks, per_task, common


def _series(tasks: list[EvalTask], per_task: dict[str, dict[str, float]], common: list[str]) -> list[dict]:
    anchor = tasks[0].id
    anchor_vals = [per_task[anchor][s] for s in common]
    series = []
    for t in tasks:
        vals = [per_task[t.id][s] for s in common]
        snap = t.config_snapshot or {}
        entry = {"task_id": t.id, "name": t.name, "endpoint_id": t.endpoint_id,
                 "model": (snap.get("endpoint") or {}).get("model"),
                 "tier": t.tier, "n_runs": t.n_runs, "scored_samples": len(per_task[t.id]),
                 "vs_anchor": None, **_rounded(bootstrap_ci(vals))}
        if t.id != anchor and common:
            comp = paired_bootstrap(anchor_vals, vals)
            entry["vs_anchor"] = {**_rounded(comp), "verdict": _verdict(comp)}
        series.append(entry)
    return series


@router.get("", response_model=CompareView)
async def compare_tasks(task_ids: str, db: AsyncSession = Depends(get_db)):
    tasks, per_task, common = await _load(db, task_ids)
    # bootstrap 是纯 CPU 计算，放到线程里，避免大数据集时卡住其他请求
    series = await asyncio.to_thread(_series, tasks, per_task, common)
    return {"anchor_task_id": tasks[0].id, "paired_samples": len(common),
            "dataset_version_id": tasks[0].dataset_version_id,
            "dataset_version": (tasks[0].config_snapshot or {}).get("dataset_version"),
            "holdout": await _is_holdout(db, tasks[0]), "series": series}


@router.get("/samples", response_model=CompareSampleList)
async def compare_samples(task_ids: str,
                          focus: str | None = None,
                          direction: Literal["any", "worse", "better"] = "any",
                          limit: int = Query(default=20, ge=1, le=100),
                          db: AsyncSession = Depends(get_db)):
    """与锚点差距最大的样本。focus 限定只看某个任务；direction 限定比锚点差 / 好。

    多个任务时，每个样本取差距最大的那个任务作为代表（delta_task_id）。
    """
    tasks, per_task, common = await _load(db, task_ids)
    anchor, others = tasks[0].id, [t.id for t in tasks[1:]]
    if focus is not None:
        if focus not in others:
            _err(422, "BAD_FOCUS", "focus 必须是锚点以外的对比任务")
        others = [focus]

    items = []
    for sid in common:
        deltas = [(per_task[tid][sid] - per_task[anchor][sid], tid) for tid in others]
        deltas = [(d, tid) for d, tid in deltas
                  if abs(d) > 1e-9 and (direction == "any" or (d < 0) == (direction == "worse"))]
        if deltas:
            delta, tid = max(deltas, key=lambda x: abs(x[0]))
            items.append({"sample_id": sid, "delta": delta, "delta_task_id": tid,
                          "scores": {t.id: per_task[t.id][sid] for t in tasks}})
    items.sort(key=lambda i: (-abs(i["delta"]), i["sample_id"]))
    page = items[:limit]

    holdout = await _is_holdout(db, tasks[0])
    if page and not holdout:
        samples = {s.id: s for s in (await db.execute(
            select(Sample).where(Sample.id.in_([i["sample_id"] for i in page])))).scalars()}
        for item in page:
            s = samples.get(item["sample_id"])
            item["preview"] = _preview(s.input) if s else ""
    return {"total": len(items), "items": page, "holdout": holdout}


def _slices(anchor: dict[str, float], other: dict[str, float], tags: dict[str, dict], tag: str,
            common: list[str]) -> tuple[list[dict], int]:
    groups, omitted = group(tags, tag, common)
    out = []
    for value, sids in groups:
        a, o = [anchor[s] for s in sids], [other[s] for s in sids]
        comp = paired_bootstrap(a, o)
        out.append({"value": value, "n": len(sids), "anchor": _rounded(bootstrap_ci(a)),
                    "other": _rounded(bootstrap_ci(o)), "diff": {**_rounded(comp), "verdict": _verdict(comp)}})
    return out, omitted


@router.get("/slices", response_model=CompareSlices)
async def compare_slices(task_ids: str, tag: str | None = None, vs: str | None = None,
                         db: AsyncSession = Depends(get_db)):
    """按样本标签分组，比较 vs 任务（默认第二个任务）与锚点，都只用共同样本。"""
    tasks, per_task, common = await _load(db, task_ids)
    anchor, others = tasks[0].id, [t.id for t in tasks[1:]]
    if vs is None:
        vs = others[0]
    elif vs not in others:
        _err(422, "BAD_VS", "vs 必须是锚点以外的对比任务")
    tags = await load_tags(db, common)
    keys = tag_keys(tags)
    if tag is None and keys:
        tag = keys[0]["key"]
    slices, omitted = (await asyncio.to_thread(_slices, per_task[anchor], per_task[vs], tags, tag, common)
                       if tag else ([], 0))
    return {"tags": keys, "tag": tag, "anchor_task_id": anchor, "vs_task_id": vs,
            "slices": slices, "omitted_values": omitted}
