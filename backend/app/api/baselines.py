"""基线与回归门禁：显著劣化判定 + promote 双确认审批。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.aggregation import aggregate_per_sample
from app.db import get_db
from app.models import Baseline, EvalResult, EvalTask, Generation
from app.schemas import BaselineCheckRequest, BaselineCreate, PromoteRequest
from app.security import require_token
from app.stats import is_significant_regression, paired_bootstrap

router = APIRouter(prefix="/baselines", tags=["baselines"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


@router.post("", status_code=201)
async def create_baseline(req: BaselineCreate, db: AsyncSession = Depends(get_db)):
    task = await db.get(EvalTask, req.task_id)
    if task is None or task.status != "done":
        _err(409, "TASK_NOT_READY", "基线任务不存在或未跑完")
    bl = Baseline(name=req.name, task_id=req.task_id,
                  thresholds={"effect_threshold": req.effect_threshold})
    db.add(bl)
    await db.commit()
    return {"id": bl.id, "name": bl.name}


@router.post("/{baseline_id}:promote")
async def promote_baseline(baseline_id: str, req: PromoteRequest, db: AsyncSession = Depends(get_db)):
    """更换 baseline 指向的任务：提案人 + 复核人双确认，防随手覆盖。"""
    if req.proposer == req.reviewer:
        _err(422, "DUAL_CONTROL", "提案人与复核人不得相同")
    bl = await db.get(Baseline, baseline_id)
    if bl is None:
        _err(404, "BASELINE_NOT_FOUND", "基线不存在")
    task = await db.get(EvalTask, req.task_id)
    if task is None or task.status != "done":
        _err(409, "TASK_NOT_READY", "目标任务不存在或未跑完")
    bl.task_id = task.id
    bl.approval = {"proposer": req.proposer, "reviewer": req.reviewer}
    await db.commit()
    return {"id": bl.id, "task_id": bl.task_id, "approval": bl.approval}


async def _sample_scores(db: AsyncSession, task: EvalTask) -> dict[str, float]:
    """{sample_id: 多次 run 的均分}。与报告共用 aggregate_per_sample，保证口径一致。"""
    snap = task.config_snapshot
    weights = {g["grader_id"]: float(g.get("weight", 1.0)) for g in snap["graders"]}
    gtypes = {g["grader_id"]: g["type"] for g in snap["graders"]}
    rows = (await db.execute(
        select(Generation.sample_id, Generation.run_index,
               EvalResult.grader_id, EvalResult.score, EvalResult.passed, EvalResult.error)
        .join(EvalResult, EvalResult.generation_id == Generation.id)
        .where(EvalResult.task_id == task.id))).all()
    result_rows = [(sid, run, gid, gtypes.get(gid, ""), score, passed, err)
                   for sid, run, gid, score, passed, err in rows]
    gen_source = task.generation_source_id or task.id
    failed_runs = [(sid, run) for sid, run in (await db.execute(
        select(Generation.sample_id, Generation.run_index)
        .where(Generation.task_id == gen_source, Generation.error != ""))).all()]
    per_sample, _missing = aggregate_per_sample(result_rows, weights, failed_runs)
    return per_sample


@router.post("/{baseline_id}/check")
async def check_regression(baseline_id: str, req: BaselineCheckRequest,
                           db: AsyncSession = Depends(get_db)):
    """CI 门禁：配对 bootstrap 判定显著劣化，返回 pass/fail + 证据链。"""
    bl = await db.get(Baseline, baseline_id)
    if bl is None:
        _err(404, "BASELINE_NOT_FOUND", "基线不存在")
    base_task = await db.get(EvalTask, bl.task_id)
    cand_task = await db.get(EvalTask, req.candidate_task_id)
    if cand_task is None:
        _err(404, "TASK_NOT_FOUND", "候选任务不存在")
    # 前置校验：候选必须已跑完，且与基线同层级、同数据集版本，否则比的不是一回事
    if cand_task.status != "done":
        _err(409, "CANDIDATE_NOT_DONE",
             f"候选任务尚未完成（status={cand_task.status}），不能拿部分结果做门禁")
    if base_task is not None and cand_task.dataset_version_id != base_task.dataset_version_id:
        _err(422, "VERSION_MISMATCH", "候选与基线的数据集版本不一致，无法比较")
    if base_task is not None and req.tier != base_task.tier:
        _err(422, "TIER_MISMATCH", f"请求层级 {req.tier} 与基线任务层级 {base_task.tier} 不一致")

    base_scores = await _sample_scores(db, base_task)
    cand_scores = await _sample_scores(db, cand_task)
    common = sorted(set(base_scores) & set(cand_scores))
    if len(common) < 30:
        _err(422, "INSUFFICIENT_OVERLAP",
             f"配对样本不足（{len(common)} < 30），无法做显著性判定")

    comparison = paired_bootstrap([base_scores[s] for s in common],
                                  [cand_scores[s] for s in common])
    threshold = float(bl.thresholds.get("effect_threshold", 0.03))
    regressed = is_significant_regression(comparison, threshold)

    # 证据链：贡献最大的 badcase Top-N
    diffs = sorted(((s, cand_scores[s] - base_scores[s]) for s in common), key=lambda x: x[1])
    evidence = [{"sample_id": s, "delta": round(d, 4),
                 "baseline": round(base_scores[s], 4), "candidate": round(cand_scores[s], 4)}
                for s, d in diffs[:10]]
    return {
        "pass": not regressed,
        "tier": req.tier,
        "comparison": {k: round(v, 4) if isinstance(v, float) else v for k, v in comparison.items()},
        "effect_threshold": threshold,
        "verdict": "显著劣化" if regressed else "无显著劣化（波动在置信区间内）",
        "evidence_top_badcases": evidence,
    }
