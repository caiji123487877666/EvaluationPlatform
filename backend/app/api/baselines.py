"""基线与回归门禁：显著劣化判定 + 更换基线两人审批（提案 → 另一登录账号复核）。

审批记录存在 Baseline.approval：pending 是唯一的待复核提案，history 只追加，
通过 / 驳回 / 撤回都留痕。每次给出结论的门禁检查写入 baseline_checks。
"""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.aggregation import load_task_scores
from app.api.console_schemas import AutoGateView, BaselineCreated, BaselineList, BaselineView, GateCheck, GateCheckList
from app.db import get_db
from app.models import AutoGateRun, Baseline, BaselineCheck, EvalTask, Report
from app.schemas import BaselineCheckRequest, BaselineCreate, DecisionRequest, ProposeRequest
from app.security import Principal, require_token
from app.gate import GateError, run_gate

router = APIRouter(prefix="/baselines", tags=["baselines"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


# ---------------- 视图 ----------------

async def _task_briefs(db: AsyncSession, ids: set[str | None]) -> dict[str, dict]:
    """批量取任务摘要（名称、模型、总分区间），供列表与审批页展示，避免逐条查询。"""
    ids = {i for i in ids if i}
    if not ids:
        return {}
    tasks = (await db.execute(select(EvalTask).where(EvalTask.id.in_(ids)))).scalars().all()
    reports = (await db.execute(select(Report.task_id, Report.metrics)
                                .where(Report.task_id.in_(ids)))).all()
    overall = {tid: (m or {}).get("overall") for tid, m in reports}
    out = {}
    for t in tasks:
        snap = t.config_snapshot or {}
        out[t.id] = {"id": t.id, "name": t.name, "tier": t.tier,
                     "model": (snap.get("endpoint") or {}).get("model"),
                     "dataset_version_id": t.dataset_version_id,
                     "dataset_version": snap.get("dataset_version"),
                     "overall": overall.get(t.id)}
    return out


def _check_view(c: BaselineCheck, briefs: dict[str, dict]) -> dict:
    return {
        "id": c.id, "baseline_id": c.baseline_id,
        "baseline_task_id": c.baseline_task_id, "baseline_task": briefs.get(c.baseline_task_id),
        "candidate_task_id": c.candidate_task_id, "candidate_task": briefs.get(c.candidate_task_id),
        "pass": c.passed,
        "tier": c.tier,
        "comparison": c.comparison,
        "effect_threshold": c.effect_threshold,
        "verdict": "无显著劣化" if c.passed else "显著劣化",
        "evidence_top_badcases": c.evidence,
        "triggered_by": c.triggered_by,
        "created_at": c.created_at.isoformat(),
    }


async def _latest_checks(db: AsyncSession, baselines: list[Baseline]) -> dict[str, BaselineCheck]:
    """每条基线针对【当前基线任务】的最近一次检查；换过基线后旧结论不再代表现状。"""
    if not baselines:
        return {}
    rn = func.row_number().over(partition_by=BaselineCheck.baseline_id,
                                order_by=(BaselineCheck.created_at.desc(), BaselineCheck.id)).label("rn")
    ranked = (select(BaselineCheck.id, rn)
              .join(Baseline, (Baseline.id == BaselineCheck.baseline_id)
                    & (Baseline.task_id == BaselineCheck.baseline_task_id))
              .where(Baseline.id.in_([b.id for b in baselines]))).subquery()
    rows = (await db.execute(select(BaselineCheck).join(ranked, ranked.c.id == BaselineCheck.id)
                             .where(ranked.c.rn == 1))).scalars().all()
    return {c.baseline_id: c for c in rows}


async def _baseline_views(db: AsyncSession, baselines: list[Baseline]) -> list[dict]:
    checks = await _latest_checks(db, baselines)
    ids: set[str | None] = {b.task_id for b in baselines}
    for b in baselines:
        approval = b.approval or {}
        for rec in [approval.get("pending") or {}, *approval.get("history", [])]:
            ids |= {rec.get("task_id"), rec.get("from_task_id")}
    ids |= {c.candidate_task_id for c in checks.values()}
    briefs = await _task_briefs(db, ids)

    def history_item(rec: dict) -> dict:
        # 早期记录只有「通过」一种，时间字段叫 approved_at
        return {**rec, "task": briefs.get(rec["task_id"]), "from_task": briefs.get(rec.get("from_task_id")),
                "outcome": rec.get("outcome", "approved"),
                "decided_at": rec.get("decided_at") or rec.get("approved_at")}

    out = []
    for b in baselines:
        approval = b.approval or {}
        task, pending = briefs.get(b.task_id), approval.get("pending")
        out.append({
            "id": b.id, "name": b.name, "task_id": b.task_id, "task": task,
            "task_name": task["name"] if task else "",
            "dataset_version_id": task["dataset_version_id"] if task else None,
            "tier": task["tier"] if task else None,
            "effect_threshold": float((b.thresholds or {}).get("effect_threshold", 0.03)),
            "pending": {**pending, "task": briefs.get(pending["task_id"])} if pending else None,
            "history": [history_item(r) for r in approval.get("history", [])],
            "last_check": _check_view(checks[b.id], briefs) if b.id in checks else None,
            "created_at": b.created_at.isoformat() if b.created_at else None})
    return out


async def _baseline_view(db: AsyncSession, bl: Baseline) -> dict:
    return (await _baseline_views(db, [bl]))[0]


async def _get_baseline(db: AsyncSession, baseline_id: str, *, lock: bool = False) -> Baseline:
    """lock=True 时锁行：审批状态是读-改-写，两人同时操作不能互相覆盖。"""
    bl = await db.get(Baseline, baseline_id, with_for_update=True if lock else None)
    if bl is None:
        _err(404, "BASELINE_NOT_FOUND", "基线不存在")
    return bl


# ---------------- 基线 ----------------

@router.post("", status_code=201, response_model=BaselineCreated)
async def create_baseline(req: BaselineCreate, db: AsyncSession = Depends(get_db)):
    task = await db.get(EvalTask, req.task_id)
    if task is None or task.status != "done":
        _err(409, "TASK_NOT_READY", "基线任务不存在或未跑完")
    bl = Baseline(name=req.name, task_id=req.task_id,
                  thresholds={"effect_threshold": req.effect_threshold})
    db.add(bl)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        _err(409, "NAME_TAKEN", "已有同名基线")
    return {"id": bl.id, "name": bl.name}


@router.get("", response_model=BaselineList)
async def list_baselines(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Baseline).order_by(Baseline.created_at.desc()))).scalars().all()
    return {"items": await _baseline_views(db, list(rows))}


@router.get("/{baseline_id}", response_model=BaselineView)
async def get_baseline(baseline_id: str, db: AsyncSession = Depends(get_db)):
    return await _baseline_view(db, await _get_baseline(db, baseline_id))


# ---------------- 两人审批 ----------------

def _require_user(principal: Principal) -> str:
    if not principal.is_user:
        _err(403, "USER_REQUIRED", "基线变更需要用登录账号操作，服务 Token 不能参与审批")
    return principal.username


def _pending_for_decision(bl: Baseline, req: DecisionRequest | None) -> dict:
    pending = (bl.approval or {}).get("pending")
    if not pending:
        _err(409, "NO_PENDING", "没有待复核的提案")
    if req and req.proposed_at and req.proposed_at != pending["proposed_at"]:
        _err(409, "PROPOSAL_CHANGED", "提案已被更新，请刷新后重新查看")
    return pending


def _close_proposal(bl: Baseline, pending: dict, outcome: str, reviewer: str) -> None:
    approval = dict(bl.approval or {})
    approval["history"] = [*approval.get("history", []), {
        **pending, "from_task_id": bl.task_id, "outcome": outcome, "reviewer": reviewer,
        "decided_at": datetime.now(timezone.utc).isoformat()}]
    approval["pending"] = None
    bl.approval = approval  # 整体赋值，JSON 列原地修改不会被 ORM 感知


@router.post("/{baseline_id}:propose", response_model=BaselineView)
async def propose_baseline(baseline_id: str, req: ProposeRequest,
                           principal: Principal = Depends(require_token),
                           db: AsyncSession = Depends(get_db)):
    """更换基线第一步：提案。提案人取自登录身份，不再由请求体自报。"""
    proposer = _require_user(principal)
    bl = await _get_baseline(db, baseline_id, lock=True)
    if (bl.approval or {}).get("pending"):
        _err(409, "PENDING_EXISTS", "已有待复核的提案，请先复核或撤回")
    task = await db.get(EvalTask, req.task_id)
    if task is None or task.status != "done":
        _err(409, "TASK_NOT_READY", "目标任务不存在或未跑完")
    if task.id == bl.task_id:
        _err(409, "SAME_TASK", "目标任务就是当前基线任务")
    bl.approval = {**(bl.approval or {}), "pending": {
        "task_id": task.id, "proposer": proposer, "reason": req.reason,
        "proposed_at": datetime.now(timezone.utc).isoformat()}}
    await db.commit()
    return await _baseline_view(db, bl)


@router.post("/{baseline_id}:approve", response_model=BaselineView)
async def approve_baseline(baseline_id: str, req: DecisionRequest | None = None,
                           principal: Principal = Depends(require_token),
                           db: AsyncSession = Depends(get_db)):
    """更换基线第二步：复核通过。复核人必须是另一个登录账号。"""
    reviewer = _require_user(principal)
    bl = await _get_baseline(db, baseline_id, lock=True)
    pending = _pending_for_decision(bl, req)
    if pending["proposer"] == reviewer:
        _err(403, "DUAL_CONTROL", "提案人与复核人不得是同一人")
    task = await db.get(EvalTask, pending["task_id"])
    if task is None or task.status != "done":
        _err(409, "TASK_NOT_READY", "提案的目标任务不存在或未跑完")
    _close_proposal(bl, pending, "approved", reviewer)  # 先记 from_task_id，再切换
    bl.task_id = task.id
    await db.commit()
    return await _baseline_view(db, bl)


@router.post("/{baseline_id}:reject", response_model=BaselineView)
async def reject_baseline(baseline_id: str, req: DecisionRequest | None = None,
                          principal: Principal = Depends(require_token),
                          db: AsyncSession = Depends(get_db)):
    """撤回或驳回待复核的提案（提案人撤回或复核人驳回均可），同样写入审批历史。"""
    user = _require_user(principal)
    bl = await _get_baseline(db, baseline_id, lock=True)
    pending = _pending_for_decision(bl, req)
    _close_proposal(bl, pending, "withdrawn" if pending["proposer"] == user else "rejected", user)
    await db.commit()
    return await _baseline_view(db, bl)


# ---------------- 门禁 ----------------

async def _sample_scores(db: AsyncSession, task: EvalTask) -> dict[str, float]:
    """{sample_id: 多次 run 的均分}。与报告共用 load_task_scores，保证口径一致。"""
    return (await load_task_scores(db, task))["per_sample"]


@router.post("/{baseline_id}/check", response_model=GateCheck)
async def check_regression(baseline_id: str, req: BaselineCheckRequest,
                           db: AsyncSession = Depends(get_db),
                           principal: Principal = Depends(require_token)):
    """CI 门禁：配对 bootstrap 判定显著劣化，返回 pass/fail + 证据链，并写入检查历史。

    前置校验不通过（4xx）时没有结论，不落库。
    """
    bl = await _get_baseline(db, baseline_id)
    cand_task = await db.get(EvalTask, req.candidate_task_id)
    if cand_task is None:
        _err(404, "TASK_NOT_FOUND", "候选任务不存在")
    try:
        check = await run_gate(db, bl, cand_task, req.tier, principal.username)
    except GateError as e:
        _err(e.status, e.code, e.message)
    return _check_view(check, await _task_briefs(db, {check.baseline_task_id, check.candidate_task_id}))


@router.get("/{baseline_id}/checks", response_model=GateCheckList)
async def list_checks(baseline_id: str,
                      result: Literal["pass", "fail"] | None = None,
                      offset: int = Query(default=0, ge=0),
                      limit: int = Query(default=20, ge=1, le=100),
                      db: AsyncSession = Depends(get_db)):
    """门禁检查历史，最新在前。"""
    await _get_baseline(db, baseline_id)
    cond = [BaselineCheck.baseline_id == baseline_id]
    if result:
        cond.append(BaselineCheck.passed.is_(result == "pass"))
    total = (await db.execute(select(func.count()).select_from(BaselineCheck).where(*cond))).scalar_one()
    rows = (await db.execute(select(BaselineCheck).where(*cond)
                             .order_by(BaselineCheck.created_at.desc(), BaselineCheck.id)
                             .offset(offset).limit(limit))).scalars().all()
    briefs = await _task_briefs(db, {i for c in rows for i in (c.baseline_task_id, c.candidate_task_id)})
    return {"total": total, "offset": offset, "limit": limit,
            "items": [_check_view(c, briefs) for c in rows]}


# 任务视角：某个任务作为候选参加过的门禁检查（报告页展示自动门禁结果）
task_router = APIRouter(prefix="/eval-tasks", tags=["baselines"], dependencies=[Depends(require_token)])


@task_router.get("/{task_id}/gate-checks", response_model=list[GateCheck])
async def task_gate_checks(task_id: str, db: AsyncSession = Depends(get_db)):
    if await db.get(EvalTask, task_id) is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    rows = (await db.execute(select(BaselineCheck).where(BaselineCheck.candidate_task_id == task_id)
                             .order_by(BaselineCheck.created_at.desc(), BaselineCheck.id)
                             .limit(20))).scalars().all()
    briefs = await _task_briefs(db, {i for c in rows for i in (c.baseline_task_id, c.candidate_task_id)})
    return [_check_view(c, briefs) for c in rows]


@task_router.get("/{task_id}/auto-gate", response_model=AutoGateView | None)
async def task_auto_gate(task_id: str, db: AsyncSession = Depends(get_db)):
    """任务的自动门禁状态；创建时没选基线（或升级前创建、尚未执行）时返回 null。"""
    if await db.get(EvalTask, task_id) is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    run = await db.get(AutoGateRun, task_id)
    if run is None:
        return None
    bl = await db.get(Baseline, run.baseline_id)
    check = await db.get(BaselineCheck, run.check_id) if run.check_id else None
    view = None
    if check is not None:
        view = _check_view(check, await _task_briefs(db, {check.baseline_task_id, check.candidate_task_id}))
    return {"status": run.status, "baseline_id": run.baseline_id, "baseline_name": bl.name if bl else None,
            "reason": run.reason, "attempts": run.attempts, "check": view,
            "updated_at": run.updated_at.isoformat() if run.updated_at else None}
