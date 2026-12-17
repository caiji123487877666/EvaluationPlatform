"""统一聚合逻辑：报告（aggregate_task）与门禁（baseline check / compare）共用。

单轮（sample_id, run_index）的打分规则：
  1. 有效规则评分器（非 error）有未通过 → 一票否决，该轮记 0
  2. 否则，有有效质量评分器结果 → 按 TaskGrader.weight 加权平均
  3. 否则，任务【没有配置】质量评分器（纯规则任务）→ 规则全过记 1.0
  4. 否则（配置了质量评分器但全部出错）→ 该轮缺失，不计入均值，计入 missing
推理失败的轮次固定记 0；限流（RATE_LIMITED）不是模型失败，不在此计 0，
由 Worker 负责重试（见 worker.py）。
"""
from collections import defaultdict

from sqlalchemy import select

# 结果行: (sample_id, run_index, grader_id, grader_type, score, passed, error)
ResultRow = tuple[str, int, str, str, float, bool, str]

RATE_LIMITED_PREFIX = "RATE_LIMITED:"


def aggregate_per_sample(rows: list[ResultRow],
                         weights: dict[str, float],
                         failed_runs: list[tuple[str, int]] | None = None,
                         *,
                         has_quality_graders: bool = True,
                         ) -> tuple[dict[str, float], dict[str, int]]:
    """返回 ({sample_id: 样本总分}, {sample_id: 缺失轮次计数})。

    has_quality_graders：任务快照里是否配置了非 rule 评分器。纯规则任务必须传 False，
    否则“规则全过、没有质量分”的轮次会被误判为缺失，整个任务没有分数。
    """
    per_run: dict[tuple[str, int], list[ResultRow]] = defaultdict(list)
    for row in rows:
        per_run[(row[0], row[1])].append(row)

    per_sample: dict[str, list[float]] = defaultdict(list)
    missing: dict[str, int] = defaultdict(int)

    # 推理失败轮次固定 0 分
    for sid, _run in failed_runs or []:
        per_sample[sid].append(0.0)

    for (sample_id, _run), run_rows in per_run.items():
        valid = [r for r in run_rows if not r[6]]  # 排除评分器自身错误
        rule_rows = [r for r in valid if r[3] == "rule"]
        quality_rows = [r for r in valid if r[3] != "rule"]

        if any(not r[5] for r in rule_rows):
            per_sample[sample_id].append(0.0)  # 1. 一票否决
        elif quality_rows:
            total_w = sum(weights.get(r[2], 1.0) for r in quality_rows)
            weighted = sum(r[4] * weights.get(r[2], 1.0) for r in quality_rows)
            per_sample[sample_id].append(weighted / total_w if total_w else 0.0)  # 2.
        elif rule_rows and not has_quality_graders:
            per_sample[sample_id].append(1.0)  # 3. 纯规则任务，规则全过
        else:
            missing[sample_id] += 1  # 4. 质量评分器全部出错 / 规则也全部出错 → 缺失

    return ({sid: sum(scores) / len(scores)
             for sid, scores in per_sample.items() if scores},
            dict(missing))


def per_grader_run_variance(rows: list[ResultRow]) -> dict[str, list[float]]:
    """同一 (评分器, 样本) 在多次 run 间的分数列表，供高方差分析。

    规则分（0/1）天然两极，方差分析只对非规则评分器有意义。
    """
    series: dict[tuple[str, str], list[float]] = defaultdict(list)
    for sample_id, _run, grader_id, gtype, score, _passed, error in rows:
        if error or gtype == "rule":
            continue
        series[(grader_id, sample_id)].append(score)
    out: dict[str, list[float]] = defaultdict(list)
    for (grader_id, sample_id), scores in series.items():
        out[grader_id].append(max(scores) - min(scores) if len(scores) > 1 else 0.0)
    return out


async def load_task_scores(session, task, sample_ids: list[str] | None = None) -> dict:
    """从 DB 取一个任务的评分明细并聚合 —— 报告、门禁、对比的唯一取数入口。

    返回 {"per_sample", "missing", "result_rows", "failed_runs", "rate_limited_runs"}。
    sample_ids 给定时只取这些样本（单样本详情页用，避免整任务全量计算）。
    """
    from app.models import EvalResult, Generation  # 延迟导入，保持上面纯函数可独立测试

    snap = task.config_snapshot
    weights = {g["grader_id"]: float(g.get("weight", 1.0)) for g in snap["graders"]}
    gtypes = {g["grader_id"]: g["type"] for g in snap["graders"]}
    has_quality = any(g["type"] != "rule" for g in snap["graders"])

    result_stmt = (
        select(Generation.sample_id, Generation.run_index,
               EvalResult.grader_id, EvalResult.score, EvalResult.passed, EvalResult.error)
        .join(EvalResult, EvalResult.generation_id == Generation.id)
        .where(EvalResult.task_id == task.id))
    if sample_ids is not None:
        result_stmt = result_stmt.where(Generation.sample_id.in_(sample_ids))
    rows = (await session.execute(result_stmt)).all()
    result_rows = [(sid, run, gid, gtypes.get(gid, ""), score, passed, err)
                   for sid, run, gid, score, passed, err in rows]

    gen_source = task.generation_source_id or task.id
    error_stmt = (select(Generation.sample_id, Generation.run_index, Generation.error)
                  .where(Generation.task_id == gen_source, Generation.error != ""))
    if sample_ids is not None:
        error_stmt = error_stmt.where(Generation.sample_id.in_(sample_ids))
    error_rows = (await session.execute(error_stmt)).all()
    failed_runs = [(sid, run) for sid, run, err in error_rows
                   if not err.startswith(RATE_LIMITED_PREFIX)]
    rate_limited_runs = [(sid, run) for sid, run, err in error_rows
                         if err.startswith(RATE_LIMITED_PREFIX)]

    per_sample, missing = aggregate_per_sample(result_rows, weights, failed_runs,
                                               has_quality_graders=has_quality)
    return {"per_sample": per_sample, "missing": missing, "result_rows": result_rows,
            "failed_runs": failed_runs, "rate_limited_runs": rate_limited_runs}
