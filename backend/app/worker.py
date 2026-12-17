"""arq Worker：生成 → 评分 → 聚合 三阶段流水线。

- 阶段一（生成）：按分片并发推理，原始输出落盘 MinIO，失败样本也落账（error 字段）；
- 阶段二（评分）：复用落盘输出（rescore 场景零重复推理），规则一票否决先行；
- 阶段三（聚合）：统一聚合函数（报告与门禁同口径）、bootstrap CI、方差、成本汇总。

可靠性约束：
- 三个阶段任何异常都会把任务置为 failed，不会永远停在 running；
- (task_id, sample_id, run_index) / (generation_id, grader_id) 唯一约束 + 先查后写，
  arq 超时重放时幂等，不重复计入；
- 分片（150 条/片）入队，避免万级样本一次性创建协程，进度以数据库为准。
"""
import asyncio
import logging
import random
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select

from app import storage
from app.aggregation import aggregate_per_sample, per_grader_run_variance
from app.config import get_settings
from app.db import SessionLocal
from app.graders import build_grader
from app.llm import LLMClient
from app.models import EvalResult, EvalTask, Generation, ModelEndpoint, Report, Sample
from app.queue import arq_settings, get_queue, raw_redis
from app.security import decrypt_secret
from app.stats import bootstrap_ci

logger = logging.getLogger("eval-worker")

BATCH_SIZE = 50
SHARD_SIZE = 150  # 每个生成分片的样本数
MAX_FAILURE_RATIO = 0.2  # 推理失败率超过 20% 直接判任务失败


async def _get_task(session, task_id) -> EvalTask:
    task = await session.get(EvalTask, task_id)
    if task is None:
        raise RuntimeError(f"任务不存在: {task_id}")
    return task


async def _fail_task(task_id: str, stage: str, exc: Exception) -> str:
    """阶段级兜底：任何未捕获异常都把任务置为 failed。"""
    logger.exception("task=%s stage=%s failed: %s", task_id, stage, exc)
    try:
        async with SessionLocal() as session:
            task = await session.get(EvalTask, task_id)
            if task is not None and task.status not in ("cancelled",):
                task.status = "failed"
                task.error = f"{stage} 阶段异常: {type(exc).__name__}: {exc}"[:500]
                task.finished_at = datetime.now(timezone.utc)
                await session.commit()
    except Exception:
        logger.exception("task=%s 标记 failed 失败", task_id)
    return "failed"


def _llm_client_from_snapshot(snap_endpoint: dict, api_key: str, mask: bool) -> LLMClient:
    """从不可变快照构造客户端：base_url/model/参数全部以快照为准，仅密钥取自 DB。"""
    return LLMClient(snap_endpoint["base_url"], api_key, snap_endpoint["model"],
                     endpoint_id=snap_endpoint["id"], rpm=snap_endpoint.get("rpm_limit"),
                     mask=mask)


def _build_messages(sample_input: dict) -> list[dict]:
    if "messages" in sample_input:
        return sample_input["messages"]
    return [{"role": "user", "content": str(sample_input.get("question", sample_input))}]


async def _is_cancelled(task_id: str) -> bool:
    return await raw_redis().get(f"task:{task_id}:status") == "cancelled"


async def _progress(task_id: str, done: int, total: int) -> None:
    await raw_redis().set(f"task:{task_id}:progress", f"{done}/{total}", ex=3600)


async def _load_samples(session, snap: dict) -> list[Sample]:
    """确定性样本顺序：order_by 主键，冒烟层在同一有序序列上定种子抽样。

    PG 不保证无序查询的返回顺序；没有 order_by 时，即使随机种子固定，
    基线与候选也可能抽到不同子集，门禁比较就失真了。
    """
    samples = (await session.execute(
        select(Sample).where(Sample.version_id == snap["dataset_version_id"])
        .order_by(Sample.id))).scalars().all()
    settings = get_settings()
    if snap["tier"] == "smoke" and len(samples) > settings.smoke_sample_size:
        rng = random.Random(42)  # 确定性随机抽样：同一数据集版本必得同一子集
        samples = rng.sample(samples, settings.smoke_sample_size)
        samples.sort(key=lambda s: s.id)  # 抽样后恢复稳定顺序，保证分片边界一致
    return samples


# ---------- 阶段一：生成（分片） ----------

async def run_generation(ctx: dict, task_id: str) -> str:
    """入口：加载样本、切分片、入队 run_generation_shard。"""
    try:
        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            if task.status == "cancelled":
                return "cancelled"
            snap = task.config_snapshot
            task.status, task.phase = "running", "generate"
            await session.commit()
            samples = await _load_samples(session, snap)

        total = len(samples) * snap["n_runs"]
        n_shards = max(1, (len(samples) + SHARD_SIZE - 1) // SHARD_SIZE)
        redis = raw_redis()
        await redis.set(f"task:{task_id}:gen_total", total, ex=86400)
        await redis.set(f"task:{task_id}:shards_total", n_shards, ex=86400)
        await redis.set(f"task:{task_id}:shards_done", 0, ex=86400)
        await redis.set(f"task:{task_id}:tokens", 0, ex=86400)

        queue = await get_queue()
        for idx in range(n_shards):
            await queue.enqueue_job("run_generation_shard", task_id, idx)
        logger.info("task=%s 生成阶段入队 %d 个分片，共 %d 次调用", task_id, n_shards, total)
        return f"shards-enqueued:{n_shards}"
    except Exception as exc:
        return await _fail_task(task_id, "generate", exc)


async def run_generation_shard(ctx: dict, task_id: str, shard_idx: int) -> str:
    """生成一个分片：先查已存在的 (sample_id, run_index) 跳过，重放幂等。"""
    try:
        settings = get_settings()
        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            if task.status == "cancelled":
                return "cancelled"
            snap = task.config_snapshot
            samples = await _load_samples(session, snap)
            endpoint = await session.get(ModelEndpoint, snap["endpoint"]["id"])
            if endpoint is None:
                raise RuntimeError(f"模型端点不存在: {snap['endpoint']['id']}")
            api_key = decrypt_secret(endpoint.api_key_encrypted) if endpoint.api_key_encrypted else ""
            shard_samples = samples[shard_idx * SHARD_SIZE:(shard_idx + 1) * SHARD_SIZE]
            # 断点续跑：已落账的 (sample_id, run_index) 不再重复推理
            existing = set((await session.execute(
                select(Generation.sample_id, Generation.run_index)
                .where(Generation.task_id == task_id))).all())

        client = _llm_client_from_snapshot(snap["endpoint"], api_key,
                                           mask=snap.get("mask_outbound", False))
        params = snap["endpoint"]["params"]
        semaphore = asyncio.Semaphore(settings.default_concurrency)
        budget = snap.get("budget_tokens")
        overrun = settings.cost_overrun_ratio
        redis = raw_redis()

        async def one(sample: Sample, run_index: int):
            if (sample.id, run_index) in existing:
                return None  # 幂等：已完成的调用直接跳过
            if await _is_cancelled(task_id) or await redis.get(f"task:{task_id}:paused"):
                return None
            async with semaphore:
                try:
                    result = await client.chat(_build_messages(sample.input), params)
                except Exception as e:  # 推理失败也落账：记 error，评分记 0
                    logger.warning("task=%s sample=%s run=%d 推理失败: %s",
                                   task_id, sample.id, run_index, e)
                    return Generation(
                        task_id=task_id, sample_id=sample.id, run_index=run_index,
                        raw_output_uri="", error=str(e)[:500])
            tokens = await redis.incrby(f"task:{task_id}:tokens", result.tokens_used)
            if budget and tokens > budget * overrun:
                await redis.set(f"task:{task_id}:paused", "1", ex=86400)  # 成本护栏：超 120% 暂停
            gen_id = uuid.uuid4().hex
            uri = await storage.put_text(f"tasks/{task_id}/generations/{gen_id}.txt", result.content)
            return Generation(
                id=gen_id, task_id=task_id, sample_id=sample.id, run_index=run_index,
                raw_output_uri=uri, system_fingerprint=result.system_fingerprint,
                served_model_version=result.served_model_version,
                tokens_used=result.tokens_used, latency_ms=result.latency_ms)

        jobs = [one(s, r) for s in shard_samples for r in range(snap["n_runs"])]
        async with SessionLocal() as session:
            batch: list[Generation] = []
            for coro in asyncio.as_completed(jobs):
                gen = await coro
                if gen is not None:
                    batch.append(gen)
                    if len(batch) >= BATCH_SIZE:
                        session.add_all(batch)
                        await session.commit()
                        batch = []
            if batch:
                session.add_all(batch)
                await session.commit()

        # 最后一片完成 → 汇总失败率，决定是否进入评分
        done_shards = await redis.incr(f"task:{task_id}:shards_done")
        total_shards = int(await redis.get(f"task:{task_id}:shards_total") or 1)
        if done_shards < total_shards:
            return f"shard-{shard_idx}-done"

        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            total_jobs = int(await redis.get(f"task:{task_id}:gen_total") or 0)
            failed = (await session.execute(
                select(func.count()).select_from(Generation)
                .where(Generation.task_id == task_id, Generation.error != ""))).scalar_one()
            tokens = int(await redis.get(f"task:{task_id}:tokens") or 0)
            task.cost_stats = {"tokens_used": tokens, "budget": budget,
                               "generation_failures": failed, "generation_total": total_jobs}
            task.progress = 0.5
            if await _is_cancelled(task_id):
                task.status = "cancelled"
            elif failed and total_jobs and failed / total_jobs > MAX_FAILURE_RATIO:
                task.status = "failed"  # 失败率过高：结论不可信，直接判失败
                task.error = f"推理失败率 {failed}/{total_jobs} 超 {MAX_FAILURE_RATIO:.0%} 上限"
                task.finished_at = datetime.now(timezone.utc)
            elif await redis.get(f"task:{task_id}:paused"):
                task.status = "paused"
                task.error = f"成本护栏触发：已用 {tokens} tokens，超预算 {overrun:.0%}"
            else:
                task.phase = "score"
            await session.commit()
            if task.status in ("cancelled", "failed", "paused"):
                return task.status

        queue = await get_queue()
        await queue.enqueue_job("run_scoring", task_id, None)
        return "generation-done"
    except Exception as exc:
        return await _fail_task(task_id, "generate", exc)


# ---------- 阶段二：评分 ----------

async def run_scoring(ctx: dict, task_id: str, source_task_id: str | None) -> str:
    try:
        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            if task.status == "cancelled":
                return "cancelled"
            task.status, task.phase = "running", "score"
            await session.commit()
            snap = task.config_snapshot

            gen_source = source_task_id or task.generation_source_id or task_id
            # 推理失败的生成没有输出可评，聚合时按 0 分计入
            generations = (await session.execute(
                select(Generation).where(Generation.task_id == gen_source,
                                         Generation.error == ""))).scalars().all()
            sample_ids = {g.sample_id for g in generations}
            samples = {s.id: s for s in (await session.execute(
                select(Sample).where(Sample.id.in_(sample_ids)))).scalars().all()}
            # 幂等：已评过的 (generation_id, grader_id) 跳过
            scored = set((await session.execute(
                select(EvalResult.generation_id, EvalResult.grader_id)
                .where(EvalResult.task_id == task_id))).all())

            judge_client = None
            if snap.get("judge_endpoint_id"):
                judge_ep = await session.get(ModelEndpoint, snap["judge_endpoint_id"])
                if judge_ep is None:
                    raise RuntimeError(f"评委端点不存在: {snap['judge_endpoint_id']}")
                judge_key = decrypt_secret(judge_ep.api_key_encrypted) if judge_ep.api_key_encrypted else ""
                judge_client = LLMClient(judge_ep.base_url, judge_key, judge_ep.model,
                                         endpoint_id=judge_ep.id, rpm=judge_ep.rpm_limit)

        graders = [(g, build_grader(g["type"], g["config"], judge_client)) for g in snap["graders"]]
        rule_graders = [(g, impl) for g, impl in graders if g["type"] == "rule"]
        other_graders = [(g, impl) for g, impl in graders if g["type"] != "rule"]

        async def score_one(gen: Generation):
            sample = samples[gen.sample_id]
            output = await storage.get_text(storage.key_from_uri(gen.raw_output_uri))
            outcomes: list[EvalResult] = []
            veto = False
            for g, impl in rule_graders:  # 硬门槛先行
                if (gen.id, g["grader_id"]) in scored:
                    continue
                oc = await impl.grade(sample.input, sample.reference, output)
                outcomes.append(EvalResult(generation_id=gen.id, task_id=task_id,
                                           grader_id=g["grader_id"], grader_version=g["version"],
                                           score=oc.score, passed=oc.passed,
                                           error=oc.error, detail=oc.detail))
                if not oc.passed:
                    veto = True
            if not veto:  # 一票否决：规则不过则不再消耗评分成本
                for g, impl in other_graders:
                    if (gen.id, g["grader_id"]) in scored:
                        continue
                    oc = await impl.grade(sample.input, sample.reference, output)
                    outcomes.append(EvalResult(generation_id=gen.id, task_id=task_id,
                                               grader_id=g["grader_id"], grader_version=g["version"],
                                               score=oc.score, passed=oc.passed,
                                               error=oc.error, detail=oc.detail))
            return outcomes

        semaphore = asyncio.Semaphore(get_settings().default_concurrency)

        async def guarded(gen):
            async with semaphore:
                return await score_one(gen)

        async with SessionLocal() as session:
            batch: list[EvalResult] = []
            for coro in asyncio.as_completed([guarded(g) for g in generations]):
                batch.extend(await coro)
                if len(batch) >= BATCH_SIZE:
                    session.add_all(batch)
                    await session.commit()
                    batch = []
            if batch:
                session.add_all(batch)
            task = await _get_task(session, task_id)
            task.phase = "aggregate"
            await session.commit()

        queue = await get_queue()
        await queue.enqueue_job("aggregate_task", task_id)
        return "scoring-done"
    except Exception as exc:
        return await _fail_task(task_id, "score", exc)


# ---------- 阶段三：聚合 ----------

async def aggregate_task(ctx: dict, task_id: str) -> str:
    try:
        if await _is_cancelled(task_id):
            async with SessionLocal() as session:
                task = await _get_task(session, task_id)
                task.status = "cancelled"
                await session.commit()
            return "cancelled"

        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            snap = task.config_snapshot
            weights = {g["grader_id"]: float(g.get("weight", 1.0)) for g in snap["graders"]}
            gtypes = {g["grader_id"]: g["type"] for g in snap["graders"]}

            rows = (await session.execute(
                select(Generation.sample_id, Generation.run_index,
                       EvalResult.grader_id, EvalResult.score, EvalResult.passed,
                       EvalResult.error)
                .join(EvalResult, EvalResult.generation_id == Generation.id)
                .where(EvalResult.task_id == task_id))).all()
            result_rows = [
                (sid, run, gid, gtypes.get(gid, ""), score, passed, err)
                for sid, run, gid, score, passed, err in rows
            ]
            # 推理失败的 (sample_id, run_index) 记 0 分，不悄悄丢弃
            gen_source = task.generation_source_id or task_id
            failed_runs = [(sid, run) for sid, run in (await session.execute(
                select(Generation.sample_id, Generation.run_index)
                .where(Generation.task_id == gen_source,
                       Generation.error != ""))).all()]

            # 报告与门禁共用同一聚合函数，保证两处分数一致
            per_sample = aggregate_per_sample(result_rows, weights, failed_runs)

            by_grader: dict[str, list[float]] = {}
            veto_count = 0
            for sid, run, gid, gtype, score, passed, err in result_rows:
                if err:
                    continue  # 评分器自身错误不计入
                by_grader.setdefault(gid, []).append(score)
                if gtype == "rule" and not passed:
                    veto_count += 1
            # 高方差 = 同一评分器在同一样本多次 run 间的极差（规则 0/1 不参与）
            variance = per_grader_run_variance(result_rows)
            high_variance = {gid: [r for r in ranges if r > 0.3]
                             for gid, ranges in variance.items()}
            high_variance = {gid: r for gid, r in high_variance.items() if r}

            metrics = {
                "overall": bootstrap_ci(list(per_sample.values())),
                "by_grader": {gid: bootstrap_ci(scores) for gid, scores in by_grader.items()},
                "rule_veto_count": veto_count,
                "grader_errors": sum(1 for r in result_rows if r[6]),
                "generation_failures": len(failed_runs),
                "high_variance": {gid: {"count": len(r), "max_range": round(max(r), 4)}
                                  for gid, r in high_variance.items()},
                "cost_stats": task.cost_stats,
            }
            report = Report(task_id=task_id, metrics=metrics)
            report.html_uri = await storage.put_text(
                f"tasks/{task_id}/report.html", _render_report_html(task, metrics),
                content_type="text/html")
            session.add(report)
            task.status, task.phase = "done", "done"
            task.progress = 1.0
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
        logger.info("task=%s 聚合完成 overall=%.4f", task_id, metrics["overall"]["mean"])
        return "done"
    except Exception as exc:
        return await _fail_task(task_id, "aggregate", exc)


def _render_report_html(task: EvalTask, metrics: dict) -> str:
    """P1 静态报告页（控制台在 P2 建设）。"""
    ov = metrics["overall"]
    rows = "".join(
        f"<tr><td>{gid}</td><td>{ci['mean']:.3f}</td>"
        f"<td>[{ci['ci_low']:.3f}, {ci['ci_high']:.3f}]</td><td>{ci['n']}</td></tr>"
        for gid, ci in metrics["by_grader"].items())
    hv = metrics.get("high_variance", {})
    hv_text = "，".join(f"{gid}: {v['count']} 个" for gid, v in hv.items()) or "无"
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>评测报告 {task.id}</title>
<style>body{{font-family:sans-serif;max-width:860px;margin:2rem auto;color:#1a2233}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #dbe2ee;padding:.5rem .8rem}}
th{{background:#eef2f9;text-align:left}}</style></head><body>
<h1>评测报告</h1>
<p>任务 {task.id} ｜ 层级 {task.tier} ｜ 重复采样 n={task.n_runs}</p>
<h2>总体：均值 {ov['mean']:.3f}，95% CI [{ov['ci_low']:.3f}, {ov['ci_high']:.3f}]，样本 {ov['n']}</h2>
<p>口径：规则一票否决记 0，质量分按权重加权；推理失败样本记 0；评分器错误不计入。</p>
<h2>分评分器</h2>
<table><tr><th>评分器</th><th>均值</th><th>95% CI</th><th>样本数</th></tr>{rows}</table>
<p>规则一票否决次数：{metrics['rule_veto_count']} ｜ 评分器错误：{metrics['grader_errors']} ｜
推理失败：{metrics['generation_failures']} ｜ 高方差（同一评分器跨 run 极差 &gt; 0.3）：{hv_text}</p>
</body></html>"""


class WorkerSettings:
    functions = [run_generation, run_generation_shard, run_scoring, aggregate_task]
    redis_settings = arq_settings()
    max_jobs = 20
    job_timeout = 3600
