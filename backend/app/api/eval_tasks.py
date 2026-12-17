"""评测任务：创建（幂等 + 不可变快照）、状态、取消、恢复、克隆、重评分、逐样本结果。"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.db import get_db
from app.models import Dataset, DatasetVersion, EvalResult, EvalTask, Generation, Sample
from app import queue
from app.schemas import EvalTaskCreate, RescoreRequest
from app.security import require_token
from app.services import task_service

router = APIRouter(prefix="/eval-tasks", tags=["eval-tasks"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


def _task_view(t: EvalTask) -> dict:
    return {"id": t.id, "name": t.name, "status": t.status, "phase": t.phase, "tier": t.tier,
            "progress": t.progress, "cost_stats": t.cost_stats, "error": t.error,
            "dataset_version_id": t.dataset_version_id, "endpoint_id": t.endpoint_id,
            "created_at": t.created_at.isoformat() if t.created_at else None}


@router.post("", status_code=201)
async def create_task(req: EvalTaskCreate, idempotency_key: str | None = Header(default=None),
                      db: AsyncSession = Depends(get_db)):
    task = await task_service.create_task(db, req, idempotency_key)
    return _task_view(task)


@router.get("")
async def list_tasks(cursor: str | None = None, limit: int = 20, db: AsyncSession = Depends(get_db)):
    """游标分页：排序键与游标同为 created_at（id 是随机 uuid，不能当游标用）。"""
    limit = min(limit, 100)
    stmt = select(EvalTask).order_by(EvalTask.created_at.desc(), EvalTask.id.desc()).limit(limit)
    if cursor:
        try:
            cursor_ts = datetime.fromisoformat(cursor)
        except ValueError:
            _err(422, "BAD_CURSOR", "cursor 必须是 ISO 格式时间戳（上一页最后一条的 created_at）")
        stmt = stmt.where(EvalTask.created_at < cursor_ts)
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [_task_view(t) for t in rows],
            "next_cursor": rows[-1].created_at.isoformat() if len(rows) == limit else None}


@router.get("/{task_id}")
async def get_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.get(EvalTask, task_id)
    if task is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    return _task_view(task) | {"config_snapshot": task.config_snapshot}


@router.post("/{task_id}:cancel")
async def cancel_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.get(EvalTask, task_id)
    if task is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    if task.status in ("done", "failed", "cancelled"):
        _err(409, "TASK_FINISHED", "任务已结束，无法取消")
    task.status = "cancelled"
    await db.commit()
    await queue.raw_redis().set(f"task:{task_id}:status", "cancelled", ex=3600)  # Worker 侧中断信号
    return _task_view(task)


@router.post("/{task_id}:resume")
async def resume_task(task_id: str, new_budget: int | None = Query(default=None),
                      db: AsyncSession = Depends(get_db)):
    """恢复被成本护栏暂停的任务：可选传入新的 budget_tokens，从断点续跑。"""
    task = await task_service.resume_task(db, task_id, new_budget=new_budget)
    return _task_view(task)


@router.post("/{task_id}:clone", status_code=201)
async def clone_task(task_id: str, endpoint_id: str | None = None, db: AsyncSession = Depends(get_db)):
    task = await task_service.clone_task(db, task_id, endpoint_id)
    return _task_view(task)


@router.post("/{task_id}:rescore", status_code=201)
async def rescore_task(task_id: str, req: RescoreRequest, db: AsyncSession = Depends(get_db)):
    """仅重跑评分阶段：复用已落盘原始输出，零重复推理。"""
    task = await task_service.rescore_task(db, task_id, req.graders, req.judge_endpoint_id)
    return _task_view(task)


@router.get("/{task_id}/results")
async def list_results(task_id: str, grader_id: str | None = None, max_score: float | None = None,
                       cursor: str | None = None, limit: int = 50, db: AsyncSession = Depends(get_db)):
    """逐样本下钻。hold-out 数据集：隐藏 input/reference（防泄漏进训练集/提示词）。"""
    task = await db.get(EvalTask, task_id)
    if task is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    ver = await db.get(DatasetVersion, task.dataset_version_id)
    ds = await db.get(Dataset, ver.dataset_id)
    holdout = ds.is_holdout if ds else False

    limit = min(limit, 200)
    stmt = (select(EvalResult, Generation, Sample)
            .join(Generation, EvalResult.generation_id == Generation.id)
            .join(Sample, Generation.sample_id == Sample.id)
            .where(EvalResult.task_id == task_id)
            .order_by(EvalResult.id).limit(limit))
    if grader_id:
        stmt = stmt.where(EvalResult.grader_id == grader_id)
    if max_score is not None:
        stmt = stmt.where(EvalResult.score <= max_score)
    if cursor:
        stmt = stmt.where(EvalResult.id > cursor)
    rows = (await db.execute(stmt)).all()
    items = []
    for r, g, s in rows:
        entry = {
            "result_id": r.id, "sample_id": s.id, "run_index": g.run_index,
            "grader_id": r.grader_id, "grader_version": r.grader_version,
            "score": r.score, "passed": r.passed, "error": r.error, "detail": r.detail,
            "generation_error": g.error,
            "output_uri": g.raw_output_uri,
            "system_fingerprint": g.system_fingerprint,
            "tokens_used": g.tokens_used, "latency_ms": g.latency_ms,
        }
        if not holdout:
            entry["input"] = s.input
            entry["reference"] = s.reference
        items.append(entry)
    return {"items": items, "next_cursor": items[-1]["result_id"] if len(items) == limit else None}


@router.get("/{task_id}/results/{result_id}/output")
async def get_output(task_id: str, result_id: str, db: AsyncSession = Depends(get_db)):
    r = await db.get(EvalResult, result_id)
    if r is None or r.task_id != task_id:
        _err(404, "RESULT_NOT_FOUND", "结果不存在")
    g = await db.get(Generation, r.generation_id)
    if g is None or not g.raw_output_uri:
        _err(404, "OUTPUT_NOT_FOUND", "该样本推理失败，无输出")
    return {"output": await storage.get_text(storage.key_from_uri(g.raw_output_uri))}
