"""任务服务：不可变快照、创建/克隆/重评分、幂等。"""
import json
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.models import DatasetVersion, EvalTask, Grader, ModelEndpoint, TaskGrader
from app.queue import get_queue, raw_redis
from app.schemas import EvalTaskCreate

logger = logging.getLogger("eval-platform")


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status,
                        detail={"error": {"code": code, "message": message}})


async def build_snapshot(db: AsyncSession, req: EvalTaskCreate) -> tuple[EvalTask, dict]:
    version = await db.get(DatasetVersion, req.dataset_version_id)
    if version is None:
        _err(404, "DATASET_VERSION_NOT_FOUND", "数据集版本不存在")
    endpoint = await db.get(ModelEndpoint, req.endpoint_id)
    if endpoint is None:
        _err(404, "ENDPOINT_NOT_FOUND", "模型端点不存在")

    grader_snaps = []
    for g in req.graders:
        grader = await db.get(Grader, g.grader_id)
        if grader is None:
            _err(404, "GRADER_NOT_FOUND", f"评分器不存在: {g.grader_id}")
        grader_snaps.append({
            "grader_id": grader.id, "name": grader.name, "type": grader.type,
            "version": grader.version, "weight": g.weight, "config": grader.config,
        })

    if any(g["type"] == "judge" for g in grader_snaps):
        if not req.judge_endpoint_id:
            _err(422, "JUDGE_ENDPOINT_REQUIRED", "含 judge 评分器时必须指定评委模型端点")
        if req.judge_endpoint_id == req.endpoint_id:
            _err(422, "JUDGE_ISOLATION", "评委模型与被评模型不得为同一端点")

    # 不可变快照：冻结数据集版本 + 端点全部运行配置（含 base_url/模型/限流/合并后的推理参数）
    # + 评分器/Rubric 版本 + 出站脱敏开关。Worker 只从快照取运行配置，配置可复现。
    snapshot = {
        "dataset_version_id": version.id,
        "dataset_version": version.version,
        "mask_outbound": version.dataset.mask_outbound,
        "endpoint": {"id": endpoint.id, "name": endpoint.name, "model": endpoint.model,
                     "base_url": endpoint.base_url, "rpm_limit": endpoint.rpm_limit,
                     "params": {**endpoint.default_params, **req.prompt_params}},
        "judge_endpoint_id": req.judge_endpoint_id,
        "graders": grader_snaps,
        "tier": req.tier,
        "n_runs": req.n_runs,
        "budget_tokens": req.budget_tokens,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    task = EvalTask(
        name=req.name, dataset_version_id=version.id, endpoint_id=endpoint.id,
        config_snapshot=snapshot, tier=req.tier, n_runs=req.n_runs,
    )
    db.add(task)
    await db.flush()
    for g in grader_snaps:
        db.add(TaskGrader(task_id=task.id, grader_id=g["grader_id"],
                          grader_version=g["version"], weight=g["weight"]))
    await storage.put_json(f"tasks/{task.id}/snapshot.json", snapshot)
    return task, snapshot


async def create_task(db: AsyncSession, req: EvalTaskCreate, idem_key: str | None) -> EvalTask:
    redis = raw_redis()
    if idem_key:
        # SET NX 原子占位：并发重复提交只有一个能建任务
        if not await redis.set(f"idem:{idem_key}", "creating", ex=86400, nx=True):
            for _ in range(10):  # 等先到的请求写完 task_id（最多 ~5s）
                existing = await redis.get(f"idem:{idem_key}")
                if existing and existing != "creating":
                    task = await db.get(EvalTask, existing)
                    if task is not None:
                        return task
                import asyncio
                await asyncio.sleep(0.5)
            _err(409, "IDEMPOTENCY_CONFLICT", "相同幂等键的请求正在处理中，请稍后重试")
    task, _ = await build_snapshot(db, req)
    try:
        await db.commit()
        queue = await get_queue()
        await queue.enqueue_job("run_generation", task.id)
    except Exception:
        # 提交或入队失败：任务不能停在永远等不到调度的 pending
        task.status = "failed"
        task.error = "任务提交/入队失败"
        await db.commit()
        if idem_key:
            await redis.delete(f"idem:{idem_key}")
        raise
    if idem_key:
        await redis.set(f"idem:{idem_key}", task.id, ex=86400)
    return task


async def clone_task(db: AsyncSession, task_id: str, endpoint_id: str | None) -> EvalTask:
    src = await db.get(EvalTask, task_id)
    if src is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    snap = json.loads(json.dumps(src.config_snapshot))
    if endpoint_id and endpoint_id != snap["endpoint"]["id"]:
        endpoint = await db.get(ModelEndpoint, endpoint_id)
        if endpoint is None:
            _err(404, "ENDPOINT_NOT_FOUND", "模型端点不存在")
        # 换端点 = 新任务：走 build_snapshot 重新冻结端点配置
        snap["endpoint"] = {"id": endpoint.id}
    from app.schemas import EvalTaskCreate, TaskGraderIn
    req = EvalTaskCreate(
        name=f"{src.name} (clone)" if src.name else "",
        dataset_version_id=snap["dataset_version_id"],
        endpoint_id=snap["endpoint"]["id"],
        graders=[TaskGraderIn(grader_id=g["grader_id"], weight=g["weight"]) for g in snap["graders"]],
        judge_endpoint_id=snap.get("judge_endpoint_id"),
        prompt_params=snap["endpoint"]["params"],
        tier=snap["tier"], n_runs=snap["n_runs"], budget_tokens=snap.get("budget_tokens"),
    )
    return await create_task(db, req, idem_key=None)


async def _generation_source(db: AsyncSession, task: EvalTask) -> str:
    """沿 generation_source_id 链找到最初产生生成产物的任务（重评分任务本身没有生成记录）。"""
    seen = {task.id}
    current = task
    while current.generation_source_id:
        if current.generation_source_id in seen:
            break  # 防御成环
        seen.add(current.generation_source_id)
        nxt = await db.get(EvalTask, current.generation_source_id)
        if nxt is None:
            break
        current = nxt
    return current.id


async def rescore_task(db: AsyncSession, task_id: str, graders: list, judge_endpoint_id: str | None) -> EvalTask:
    """仅重跑评分阶段：复用已落盘原始输出，零重复推理。"""
    src = await db.get(EvalTask, task_id)
    if src is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    origin_id = await _generation_source(db, src)
    snap = json.loads(json.dumps(src.config_snapshot))
    new_graders = []
    for g in graders:
        grader = await db.get(Grader, g.grader_id)
        if grader is None:
            _err(404, "GRADER_NOT_FOUND", f"评分器不存在: {g.grader_id}")
        new_graders.append({"grader_id": grader.id, "name": grader.name, "type": grader.type,
                            "version": grader.version, "weight": g.weight, "config": grader.config})
    snap["graders"] = new_graders
    snap["judge_endpoint_id"] = judge_endpoint_id or snap.get("judge_endpoint_id")

    task = EvalTask(name=f"{src.name} (rescore)" if src.name else "",
                    dataset_version_id=src.dataset_version_id, endpoint_id=src.endpoint_id,
                    config_snapshot=snap, tier=snap["tier"], n_runs=snap["n_runs"],
                    phase="score", generation_source_id=origin_id)
    db.add(task)
    await db.flush()
    for g in new_graders:
        db.add(TaskGrader(task_id=task.id, grader_id=g["grader_id"],
                          grader_version=g["version"], weight=g["weight"]))
    await storage.put_json(f"tasks/{task.id}/snapshot.json", snap)
    await db.commit()
    queue = await get_queue()
    # 评分阶段复用最初生成任务的产物
    await queue.enqueue_job("run_scoring", task.id, origin_id)
    return task


async def resume_task(db: AsyncSession, task_id: str) -> EvalTask:
    """恢复被成本护栏暂停的任务：从断点继续（已落账的生成自动跳过）。"""
    task = await db.get(EvalTask, task_id)
    if task is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    if task.status != "paused":
        _err(409, "NOT_PAUSED", "仅 paused 状态的任务可以恢复")
    task.status = "pending"
    task.error = ""
    await db.commit()
    await raw_redis().delete(f"task:{task_id}:paused")
    # 重新入队未完成的分片（已完成分片内的已落账生成会被跳过）
    redis = raw_redis()
    total_shards = int(await redis.get(f"task:{task_id}:shards_total") or 0)
    queue = await get_queue()
    if total_shards > 0:
        done_shards = int(await redis.get(f"task:{task_id}:shards_done") or 0)
        for idx in range(done_shards, total_shards):
            await queue.enqueue_job("run_generation_shard", task_id, idx)
    else:
        await queue.enqueue_job("run_generation", task_id)
    return task
