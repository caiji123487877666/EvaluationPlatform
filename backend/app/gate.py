"""回归门禁：配对 bootstrap 判定显著劣化，结论写入 baseline_checks。

手动检查（POST /baselines/{id}/check，含 CLI / CI）与任务完成后的自动检查共用 run_gate，
两边的前置校验、口径和落库完全一致。
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError

from app import notify, queue
from app.aggregation import load_task_scores
from app.db import SessionLocal
from app.models import AutoGateRun, Baseline, BaselineCheck, EvalTask
from app.stats import is_significant_regression, paired_bootstrap

logger = logging.getLogger("eval-platform")

AUTO = "auto"  # 自动检查的 triggered_by
MIN_PAIRED = 30
STALE = timedelta(minutes=10)  # running 超过这么久没结束，视为执行者已挂
SWEEP_GRACE = timedelta(minutes=2)  # 任务完成这么久仍是 pending，视为入队丢失
SWEEP_BATCH = 100


class GateError(Exception):
    """前置校验不通过：没有结论，不落库。"""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


async def run_gate(db, bl: Baseline, cand_task: EvalTask, tier: str, triggered_by: str,
                   commit: bool = True) -> BaselineCheck:
    """commit=False 时只 flush，由调用方与其他改动一起提交。"""
    base_task = await db.get(EvalTask, bl.task_id)
    if base_task is None:
        raise GateError(404, "BASELINE_TASK_NOT_FOUND", "基线指向的任务不存在")
    # 前置校验：候选必须已跑完，且与基线同层级、同数据集版本，否则比的不是一回事
    if cand_task.status != "done":
        raise GateError(409, "CANDIDATE_NOT_DONE",
                        f"候选任务尚未完成（status={cand_task.status}），不能拿部分结果做门禁")
    if cand_task.dataset_version_id != base_task.dataset_version_id:
        raise GateError(422, "VERSION_MISMATCH", "候选与基线的数据集版本不一致，无法比较")
    if tier != base_task.tier:
        raise GateError(422, "TIER_MISMATCH", f"请求层级 {tier} 与基线任务层级 {base_task.tier} 不一致")

    base_scores = (await load_task_scores(db, base_task))["per_sample"]
    cand_scores = (await load_task_scores(db, cand_task))["per_sample"]
    common = sorted(set(base_scores) & set(cand_scores))
    if len(common) < MIN_PAIRED:
        raise GateError(422, "INSUFFICIENT_OVERLAP",
                        f"配对样本不足（{len(common)} < {MIN_PAIRED}），无法做显著性判定")

    # bootstrap 是纯 CPU 计算，放到线程里，避免大数据集时卡住其他请求
    comparison = await asyncio.to_thread(paired_bootstrap, [base_scores[s] for s in common],
                                         [cand_scores[s] for s in common])
    threshold = float((bl.thresholds or {}).get("effect_threshold", 0.03))
    regressed = is_significant_regression(comparison, threshold)

    # 证据链：贡献最大的 badcase Top-N
    diffs = sorted(((s, cand_scores[s] - base_scores[s]) for s in common), key=lambda x: x[1])
    evidence = [{"sample_id": s, "delta": round(d, 4),
                 "baseline": round(base_scores[s], 4), "candidate": round(cand_scores[s], 4)}
                for s, d in diffs[:10]]
    check = BaselineCheck(
        baseline_id=bl.id, baseline_task_id=base_task.id, candidate_task_id=cand_task.id,
        tier=tier, passed=not regressed, effect_threshold=threshold,
        comparison={k: round(v, 4) if isinstance(v, float) else v for k, v in comparison.items()},
        evidence=evidence, triggered_by=triggered_by)
    db.add(check)
    if commit:
        await db.commit()
    else:
        await db.flush()
    return check


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _claim(db, task_id: str, baseline_id: str) -> bool:
    """把执行记录从 pending（或超时的 running）原子地改成 running；改到了才由本作业执行。"""
    now = _now()
    res = await db.execute(update(AutoGateRun).where(
        AutoGateRun.task_id == task_id,
        or_(AutoGateRun.status == "pending",
            and_(AutoGateRun.status == "running", AutoGateRun.updated_at < now - STALE)),
    ).values(status="running", updated_at=now, attempts=AutoGateRun.attempts + 1))
    if res.rowcount == 1:
        await db.commit()
        return True
    if (await db.execute(select(AutoGateRun.task_id).where(AutoGateRun.task_id == task_id))).first():
        await db.rollback()
        return False
    # 升级前创建的任务没有执行记录：补一行，主键冲突说明别人已经插入
    db.add(AutoGateRun(task_id=task_id, baseline_id=baseline_id, status="running", attempts=1))
    try:
        await db.commit()
        return True
    except IntegrityError:
        await db.rollback()
        return False


async def run_auto_gate(ctx: dict, task_id: str) -> str:
    """arq 作业：任务完成后与创建时选定的基线比较，并发送通知。

    - 并发 / 重放安全：先抢占执行记录，抢不到直接返回；检查记录与执行状态在同一个事务里提交；
    - 不能比较时写 skipped 和原因，报告页直接显示，不依赖通知；
    - 通知在提交之后发送，失败只记日志。
    """
    async with SessionLocal() as db:
        task = await db.get(EvalTask, task_id)
        if task is None:
            return "task-missing"
        baseline_id = (task.config_snapshot or {}).get("gate_baseline_id")
        if not baseline_id:
            return "no-gate"
        if task.status != "done":
            return "not-done"
        if not await _claim(db, task_id, baseline_id):
            return "already-handled"

        run = await db.get(AutoGateRun, task_id)
        bl = await db.get(Baseline, baseline_id)
        check, reason, quiet = None, "", False
        if bl is None:
            reason = "关联的基线已不存在"
        elif bl.task_id == task.id:
            reason, quiet = "该任务已经是这条基线的基线任务", True
        else:
            try:
                check = await run_gate(db, bl, task, task.tier, AUTO, commit=False)
            except GateError as e:
                reason = e.message
        run.status = "done" if check else "skipped"
        run.check_id = check.id if check else None
        run.reason = reason
        run.updated_at = _now()
        await db.commit()

    if check:
        await notify.gate_result(task, bl, check)
        return "pass" if check.passed else "fail"
    logger.info("task=%s 自动门禁跳过: %s", task_id, reason)
    if not quiet:
        await notify.gate_skipped(task, bl, reason)
    return "skipped"


async def sweep_auto_gates(ctx: dict) -> int:
    """定时补漏：任务已完成但自动门禁一直没执行（入队丢失），或执行者中途挂掉的，重新入队。"""
    now = _now()
    async with SessionLocal() as db:
        ids = (await db.execute(
            select(AutoGateRun.task_id).join(EvalTask, EvalTask.id == AutoGateRun.task_id).where(
                EvalTask.status == "done",
                or_(and_(AutoGateRun.status == "pending", EvalTask.finished_at < now - SWEEP_GRACE),
                    and_(AutoGateRun.status == "running", AutoGateRun.updated_at < now - STALE)),
            ).limit(SWEEP_BATCH))).scalars().all()
    if ids:
        arq_queue = await queue.get_queue()
        for tid in ids:
            await arq_queue.enqueue_job("run_auto_gate", tid)
        logger.info("自动门禁补漏：重新入队 %d 个任务", len(ids))
    return len(ids)
