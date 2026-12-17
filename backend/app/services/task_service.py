"""任务服务：不可变快照、创建/克隆/重评分、幂等、恢复。"""
import asyncio
import json
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.models import (Dataset, DatasetVersion, EvalTask, Grader, ModelEndpoint,
                        Sample, TaskGrader)
from app import queue
from app.schemas import EvalTaskCreate
from app.config import get_settings

logger = logging.getLogger("eval-platform")


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status,
                        detail={"error": {"code": code, "message": message}})


async def build_snapshot(db: AsyncSession, req: EvalTaskCreate) -> tuple[EvalTask, dict]:
    version = await db.get(DatasetVersion, req.dataset_version_id)
    if version is None:
        _err(404, "DATASET_VERSION_NOT_FOUND", "数据集版本不存在")
    # 异步会话中关系属性默认懒加载，必须显式查出来再读；否则抛 MissingGreenlet
    ds = await db.get(Dataset, version.dataset_id)
    if ds is None:
        _err(404, "DATASET_NOT_FOUND", "数据集不存在")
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

    has_judge = any(g["type"] == "judge" for g in grader_snaps)
    if has_judge:
        if not req.judge_endpoint_id:
            _err(422, "JUDGE_ENDPOINT_REQUIRED", "含 judge 评分器时必须指定评委模型端点")
        if req.judge_endpoint_id == req.endpoint_id:
            _err(422, "JUDGE_ISOLATION", "评委模型与被评模型不得为同一端点")
        judge_ep = await db.get(ModelEndpoint, req.judge_endpoint_id)
        if judge_ep is None:
            _err(404, "JUDGE_ENDPOINT_NOT_FOUND", "评委端点不存在")

    # 不可变快照：冻结全部运行配置 —— base_url/model/rpm/合并后的推理参数 +
    # 评委端点全部字段 + 评分器版本 + 出站脱敏开关。Worker 只读快照，配置可复现。
    snapshot = {
        "dataset_version_id": version.id,
        "dataset_version": version.version,
        "dataset_id": version.dataset_id,
        "mask_outbound": ds.mask_outbound,
        "endpoint": {"id": endpoint.id, "name": endpoint.name, "model": endpoint.model,
                     "base_url": endpoint.base_url, "rpm_limit": endpoint.rpm_limit,
                     "params": {**endpoint.default_params, **req.prompt_params}},
        "judge_endpoint": ({"id": judge_ep.id, "name": judge_ep.name, "model": judge_ep.model,
                             "base_url": judge_ep.base_url, "rpm_limit": judge_ep.rpm_limit,
                             "params": judge_ep.default_params}
                           if has_judge else None),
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
    redis = queue.raw_redis()
    if idem_key:
        # SET NX 原子占位：并发重复提交只有一个能建任务
        if not await redis.set(f"idem:{idem_key}", "creating", ex=86400, nx=True):
            for _ in range(10):  # 等先到的请求写完 task_id（最多 ~5s）
                existing = await redis.get(f"idem:{idem_key}")
                if existing and existing != "creating":
                    task = await db.get(EvalTask, existing)
                    if task is not None:
                        return task
                await asyncio.sleep(0.5)
            # 另一个请求可能 build_snapshot 失败了，把键清掉让本次重试
            await redis.delete(f"idem:{idem_key}")
            _err(409, "IDEMPOTENCY_CONFLICT", "相同幂等键的请求正在处理中，请稍后重试")
    try:
        task, _ = await build_snapshot(db, req)
    except HTTPException:
        if idem_key:
            await redis.delete(f"idem:{idem_key}")  # 校验失败 → 幂等键不能卡死
        raise
    try:
        await db.commit()
        arq_queue = await queue.get_queue()
        await arq_queue.enqueue_job("run_generation", task.id)
    except Exception:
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
    new_endpoint_id = endpoint_id or snap["endpoint"]["id"]
    if new_endpoint_id != snap["endpoint"]["id"]:
        endpoint = await db.get(ModelEndpoint, new_endpoint_id)
        if endpoint is None:
            _err(404, "ENDPOINT_NOT_FOUND", "模型端点不存在")
    from app.schemas import EvalTaskCreate, TaskGraderIn
    req = EvalTaskCreate(
        name=f"{src.name} (clone)" if src.name else "",
        dataset_version_id=snap["dataset_version_id"],
        endpoint_id=new_endpoint_id,
        graders=[TaskGraderIn(grader_id=g["grader_id"], weight=g["weight"]) for g in snap["graders"]],
        judge_endpoint_id=(snap["judge_endpoint"]["id"] if snap.get("judge_endpoint") else None),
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
            break
        seen.add(current.generation_source_id)
        nxt = await db.get(EvalTask, current.generation_source_id)
        if nxt is None:
            break
        current = nxt
    return current.id


async def rescore_task(db: AsyncSession, task_id: str, graders: list,
                       judge_endpoint_id: str | None) -> EvalTask:
    """仅重跑评分阶段：复用已落盘原始输出，零重复推理。"""
    src = await db.get(EvalTask, task_id)
    if src is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    if src.status != "done":
        _err(409, "TASK_NOT_DONE", "源任务未完成，不能发起重评分")
    origin_id = await _generation_source(db, src)

    # 校验新评分器集合
    has_judge = False
    new_graders = []
    for g in graders:
        grader = await db.get(Grader, g.grader_id)
        if grader is None:
            _err(404, "GRADER_NOT_FOUND", f"评分器不存在: {g.grader_id}")
        new_graders.append({"grader_id": grader.id, "name": grader.name, "type": grader.type,
                            "version": grader.version, "weight": g.weight, "config": grader.config})
        if grader.type == "judge":
            has_judge = True

    judge_ep_id = judge_endpoint_id or (src.config_snapshot.get("judge_endpoint") or {}).get("id")
    if has_judge:
        if not judge_ep_id:
            _err(422, "JUDGE_ENDPOINT_REQUIRED", "含 judge 评分器时必须指定评委模型端点")
        if judge_ep_id == src.endpoint_id:
            _err(422, "JUDGE_ISOLATION", "评委模型与被评模型不得为同一端点")

    snap = json.loads(json.dumps(src.config_snapshot))
    snap["graders"] = new_graders
    judge_ep = await db.get(ModelEndpoint, judge_ep_id) if judge_ep_id else None
    if judge_ep is not None and judge_ep_id:
        snap["judge_endpoint"] = {"id": judge_ep.id, "name": judge_ep.name, "model": judge_ep.model,
                                   "base_url": judge_ep.base_url, "rpm_limit": judge_ep.rpm_limit,
                                   "params": judge_ep.default_params}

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
    arq_queue = await queue.get_queue()
    await arq_queue.enqueue_job("run_scoring", task.id, origin_id)
    return task


async def resume_task(db: AsyncSession, task_id: str, new_budget: int | None = None) -> EvalTask:
    """恢复被成本护栏暂停的任务。

    分片是乱序完成的，done_shards 计数靠 Redis INCR 也不可靠；
    最稳妥的做法是全量重新入队所有分片 —— 已落账的生成会被 skip，
    失败的生成在续跑时会重试。
    """
    task = await db.get(EvalTask, task_id)
    if task is None:
        _err(404, "TASK_NOT_FOUND", "任务不存在")
    if task.status != "paused":
        _err(409, "NOT_PAUSED", "仅 paused 状态的任务可以恢复")
    snap = json.loads(json.dumps(task.config_snapshot))
    if new_budget is not None:
        snap["budget_tokens"] = new_budget
        task.config_snapshot = snap
    task.status = "pending"
    task.error = ""
    await db.commit()

    redis = queue.raw_redis()
    await redis.delete(f"task:{task_id}:paused")
    await redis.delete(f"task:{task_id}:tokens")
    await redis.set(f"task:{task_id}:shards_done", 0, ex=86400)

    # 重新查一遍样本数，决定分片数量
    settings = get_settings()
    SHARD_SIZE = 150
    total_samples = (await db.execute(
        select(Sample).where(Sample.version_id == snap["dataset_version_id"]).order_by(Sample.id)
    )).scalars().all()
    # 冒烟场景的样本数 = 原始样本（可能已在 paused 时被 worker 缩减）
    if snap["tier"] == "smoke" and len(total_samples) > settings.smoke_sample_size:
        rng = __import__("random").Random(42)
        total_samples = sorted(rng.sample(total_samples, settings.smoke_sample_size),
                               key=lambda s: s.id)
    total_calls = len(total_samples) * snap["n_runs"]
    n_shards = max(1, (len(total_samples) + SHARD_SIZE - 1) // SHARD_SIZE)
    await redis.set(f"task:{task_id}:shards_total", n_shards, ex=86400)
    await redis.set(f"task:{task_id}:gen_total", total_calls, ex=86400)

    arq_queue = await queue.get_queue()
    for idx in range(n_shards):
        await arq_queue.enqueue_job("run_generation_shard", task_id, idx)
    logger.info("task=%s resume 入队 %d 分片，new_budget=%s", task_id, n_shards, new_budget)
    return task
