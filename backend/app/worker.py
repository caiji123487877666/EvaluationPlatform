"""arq Worker：生成 → 评分 → 聚合 三阶段流水线。

- 阶段一（生成）：按分片并发推理，原始输出落盘 MinIO，失败样本也落账（error 字段）；
- 阶段二（评分）：复用落盘输出（rescore 场景零重复推理），规则一票否决先行；
- 阶段三（聚合）：统一聚合函数（报告与门禁同口径）、bootstrap CI、方差、成本汇总。

可靠性约束：
- 三个阶段任何异常都会把任务置为 failed，不会永远停在 running；
- (task_id, sample_id, run_index) / (generation_id, grader_id) 唯一约束 + 先查后写，
  arq 超时重放时幂等，不重复计入；
- 分片（150 条/片）入队，避免万级样本一次性创建协程；
- 限流（RateLimited）不是模型失败：不计失败率、聚合不记 0，汇总时删掉限流记录并延迟重排分片，
  超过 MAX_RATE_LIMIT_RETRIES 轮则暂停等人工 resume；
- 分片全部完成后由唯一的汇总者（SET NX）以 DB 记录数核对完整性，记录不全不进入评分；
- 每轮生成开始前（新任务 / resume / 限流重试）清掉上一轮的分片完成标记，见 sampling.py；
- 评分入队前 SET NX 加锁，避免重入时重复触发评分。
"""
import asyncio
import logging
import uuid
from datetime import datetime, timezone

from arq import cron

from sqlalchemy import delete, func, select

from app import storage
from app.aggregation import RATE_LIMITED_PREFIX, load_task_scores, per_grader_run_variance
from app import notify
from app.config import get_settings
from app.db import SessionLocal
from app.gate import run_auto_gate, sweep_auto_gates
from app.graders import build_grader
from app.llm import LLMClient, RateLimited
from app.models import EvalResult, EvalTask, Generation, ModelEndpoint, Report, Sample
from app import queue
from app.security import decrypt_secret
from app.sampling import SHARD_SIZE, load_samples, prepare_generation_round
from app.stats import bootstrap_ci

logger = logging.getLogger("eval-worker")

BATCH_SIZE = 50
MAX_FAILURE_RATIO = 0.2  # 推理失败率超过 20% 直接判任务失败（限流不算）
MAX_RATE_LIMIT_RETRIES = 3  # 限流自动重试轮数，超过则暂停等人工 resume
RATE_LIMIT_RETRY_DELAY_S = 60  # 限流重试延迟，等下一个限流窗口


async def _get_task(session, task_id) -> EvalTask:
    task = await session.get(EvalTask, task_id)
    if task is None:
        raise RuntimeError(f"任务不存在: {task_id}")
    return task


async def _notify_task(task_id: str, event: str) -> None:
    """任务失败 / 暂停时发通知。多个分片可能同时走到这里，10 分钟内同一事件只发一次。"""
    try:
        if not await queue.raw_redis().set(f"notify:{task_id}:{event}", "1", nx=True, ex=600):
            return
        async with SessionLocal() as session:
            task = await session.get(EvalTask, task_id)
        if task is not None:
            await notify.task_event(task, event)
    except Exception:
        logger.exception("task=%s %s 通知失败", task_id, event)


async def _fail_task(task_id: str, stage: str, exc: Exception) -> str:
    """阶段级兜底：任何未捕获异常都把任务置为 failed。"""
    logger.exception("task=%s stage=%s failed: %s", task_id, stage, exc)
    changed = False
    try:
        async with SessionLocal() as session:
            task = await session.get(EvalTask, task_id)
            if task is not None and task.status not in ("cancelled", "failed"):
                task.status = "failed"
                task.error = f"{stage} 阶段异常: {type(exc).__name__}: {exc}"[:500]
                task.finished_at = datetime.now(timezone.utc)
                await session.commit()
                changed = True
    except Exception:
        logger.exception("task=%s 标记 failed 失败", task_id)
    if changed:
        await _notify_task(task_id, "failed")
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
    return await queue.raw_redis().get(f"task:{task_id}:status") == "cancelled"


# ---------- 阶段一：生成（分片） ----------

async def run_generation(ctx: dict, task_id: str) -> str:
    """入口：加载样本、写分片计划、入队 run_generation_shard。"""
    try:
        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            if task.status == "cancelled":
                return "cancelled"
            snap = task.config_snapshot
            task.status, task.phase = "running", "generate"
            await session.commit()
            samples = await load_samples(session, snap)

        redis = queue.raw_redis()
        await redis.delete(f"task:{task_id}:rl_retries")
        n_shards = await prepare_generation_round(redis, task_id, len(samples), snap["n_runs"],
                                                  reset_tokens=True)
        await _enqueue_shards(task_id, n_shards)
        logger.info("task=%s 生成阶段入队 %d 个分片，共 %d 次调用",
                    task_id, n_shards, len(samples) * snap["n_runs"])
        return f"shards-enqueued:{n_shards}"
    except Exception as exc:
        return await _fail_task(task_id, "generate", exc)


async def _enqueue_shards(task_id: str, n_shards: int, defer_s: float = 0) -> None:
    arq_queue = await queue.get_queue()
    kwargs = {"_defer_by": defer_s} if defer_s else {}
    for idx in range(n_shards):
        await arq_queue.enqueue_job("run_generation_shard", task_id, idx, **kwargs)


async def run_generation_shard(ctx: dict, task_id: str, shard_idx: int) -> str:
    """生成一个分片：已落账的 (sample_id, run_index) 跳过，重放幂等。"""
    try:
        settings = get_settings()
        async with SessionLocal() as session:
            task = await _get_task(session, task_id)
            if task.status in ("cancelled", "failed"):
                return task.status
            snap = task.config_snapshot
            samples = await load_samples(session, snap)
            endpoint = await session.get(ModelEndpoint, snap["endpoint"]["id"])
            if endpoint is None:
                raise RuntimeError(f"模型端点不存在: {snap['endpoint']['id']}")
            api_key = decrypt_secret(endpoint.api_key_encrypted) if endpoint.api_key_encrypted else ""
            shard_samples = samples[shard_idx * SHARD_SIZE:(shard_idx + 1) * SHARD_SIZE]
            # 已有记录（成功或失败）一律跳过；需要重试的失败记录由 resume / 限流重试先删掉
            existing = set((await session.execute(
                select(Generation.sample_id, Generation.run_index)
                .where(Generation.task_id == task_id))).all())

        client = _llm_client_from_snapshot(snap["endpoint"], api_key,
                                           mask=snap.get("mask_outbound", False))
        params = snap["endpoint"]["params"]
        semaphore = asyncio.Semaphore(settings.default_concurrency)
        budget = snap.get("budget_tokens")
        overrun = settings.cost_overrun_ratio
        redis = queue.raw_redis()

        async def one(sample: Sample, run_index: int):
            if (sample.id, run_index) in existing:
                return None
            if await _is_cancelled(task_id) or await redis.get(f"task:{task_id}:paused"):
                return None
            async with semaphore:
                try:
                    result = await client.chat(_build_messages(sample.input), params)
                except RateLimited as e:
                    # 限流排队超时是基础设施问题：单独标记，聚合时不记 0，由汇总阶段自动重试
                    logger.warning("task=%s sample=%s run=%d 限流超时: %s",
                                   task_id, sample.id, run_index, e)
                    return Generation(
                        task_id=task_id, sample_id=sample.id, run_index=run_index,
                        raw_output_uri="", error=f"{RATE_LIMITED_PREFIX} {str(e)[:200]}")
                except Exception as e:
                    logger.warning("task=%s sample=%s run=%d 推理失败: %s",
                                   task_id, sample.id, run_index, e)
                    return Generation(
                        task_id=task_id, sample_id=sample.id, run_index=run_index,
                        raw_output_uri="", error=str(e)[:500])
            tokens = await redis.incrby(f"task:{task_id}:tokens", result.tokens_used)
            if budget and tokens > budget * overrun:
                await redis.set(f"task:{task_id}:paused", "1", ex=86400)
            gen_id = uuid.uuid4().hex
            uri = await storage.put_text(
                f"tasks/{task_id}/generations/{gen_id}.txt", result.content)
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

        # 先打自己的完成标记，再检查是否所有分片都完成
        await redis.set(f"task:{task_id}:shard_done:{shard_idx}", "1", ex=86400)
        total_shards = int(await redis.get(f"task:{task_id}:shards_total") or 1)
        for idx in range(total_shards):
            if not await redis.exists(f"task:{task_id}:shard_done:{idx}"):
                return f"shard-{shard_idx}-done"
        # 多个分片可能同时看到“全部完成”：只允许一个进入汇总
        if not await redis.set(f"task:{task_id}:finalizing", "1", nx=True, ex=600):
            return f"shard-{shard_idx}-done"
        result = await _finalize_generation(task_id)
        if result in ("paused", "failed"):
            await _notify_task(task_id, result)
        return result
    except Exception as exc:
        return await _fail_task(task_id, "generate", exc)


async def _finalize_generation(task_id: str) -> str:
    """所有分片完成后的汇总：取消 / 成本护栏 / 限流重试 / 完整性 / 失败率，然后进入评分。"""
    settings = get_settings()
    redis = queue.raw_redis()
    async with SessionLocal() as session:
        task = await _get_task(session, task_id)
        snap = task.config_snapshot
        budget = snap.get("budget_tokens")
        total_calls = int(await redis.get(f"task:{task_id}:gen_total") or 0)
        tokens = int(await redis.get(f"task:{task_id}:tokens") or 0)

        def _count(*conds):
            return select(func.count()).select_from(Generation).where(
                Generation.task_id == task_id, *conds)

        completed = (await session.execute(_count())).scalar_one()
        rate_limited = (await session.execute(
            _count(Generation.error.like(f"{RATE_LIMITED_PREFIX}%")))).scalar_one()
        failed = (await session.execute(
            _count(Generation.error != "",
                   ~Generation.error.like(f"{RATE_LIMITED_PREFIX}%")))).scalar_one()
        task.cost_stats = {"tokens_used": tokens, "budget": budget,
                           "generation_failures": failed, "generation_rate_limited": rate_limited,
                           "generation_total": total_calls}

        if await _is_cancelled(task_id):
            task.status = "cancelled"
            await session.commit()
            return "cancelled"
        if budget and tokens > budget * settings.cost_overrun_ratio:
            task.status = "paused"
            task.error = (f"成本护栏触发：已用 {tokens} tokens，超过预算 {budget} 的 "
                          f"{settings.cost_overrun_ratio:.0%}，可调高预算后 resume")
            await session.commit()
            return "paused"

        if rate_limited:
            # 限流不是模型失败：删掉这些记录，延迟后重排分片（已完成的会被跳过）
            retries = await redis.incr(f"task:{task_id}:rl_retries")
            await redis.expire(f"task:{task_id}:rl_retries", 86400)
            if retries > MAX_RATE_LIMIT_RETRIES:
                task.status = "paused"
                task.error = (f"{rate_limited} 次调用限流重试 {MAX_RATE_LIMIT_RETRIES} 轮仍未完成，"
                              "请降低并发/错峰后 resume")
                await session.commit()
                return "paused"
            await session.execute(delete(Generation).where(
                Generation.task_id == task_id,
                Generation.error.like(f"{RATE_LIMITED_PREFIX}%")))
            await session.commit()
            samples = await load_samples(session, snap)
            n_shards = await prepare_generation_round(redis, task_id, len(samples), snap["n_runs"],
                                                      reset_tokens=False)
            await _enqueue_shards(task_id, n_shards, defer_s=RATE_LIMIT_RETRY_DELAY_S)
            logger.info("task=%s %d 次调用被限流，第 %d 轮重试", task_id, rate_limited, retries)
            return "rate-limited-retry"

        if completed < total_calls:
            # 所有分片都完成了，记录却不全：说明有调用既没成功也没落失败账，不能带着缺口评分
            task.status = "failed"
            task.error = f"生成记录不完整：{completed}/{total_calls}，请检查 worker 日志后 resume 或重跑"
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
            return "failed"
        if total_calls and failed / total_calls > MAX_FAILURE_RATIO:
            task.status = "failed"
            task.error = f"推理失败率 {failed}/{total_calls} 超 {MAX_FAILURE_RATIO:.0%} 上限"
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
            return "failed"

        task.phase = "score"
        task.progress = 0.5
        await session.commit()

    # SET NX 加锁，避免评分阶段被触发两次
    if await redis.set(f"task:{task_id}:score_enqueued", "1", nx=True, ex=86400):
        arq_queue = await queue.get_queue()
        await arq_queue.enqueue_job("run_scoring", task_id, None)
    return "generation-done"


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
            # 推理失败的生成没有输出可评，直接跳过（聚合里按 0 分计入）
            generations = (await session.execute(
                select(Generation).where(Generation.task_id == gen_source,
                                         Generation.error == ""))).scalars().all()
            sample_ids = {g.sample_id for g in generations}
            samples = {s.id: s for s in (await session.execute(
                select(Sample).where(Sample.id.in_(sample_ids)))).scalars().all()}

            # 幂等：已评过的 (generation_id, grader_id) → 读已有 EvalResult 里的 passed 来决定 veto
            already_scored: dict[tuple[str, str], EvalResult] = {}
            for row in (await session.execute(
                select(EvalResult).where(EvalResult.task_id == task_id))).scalars().all():
                already_scored[(row.generation_id, row.grader_id)] = row

            # 评委端点从快照读，保持配置可复现
            judge_client = None
            judge_snap = snap.get("judge_endpoint")
            if judge_snap:
                judge_ep = await session.get(ModelEndpoint, judge_snap["id"])
                if judge_ep is None:
                    raise RuntimeError(f"评委端点不存在: {judge_snap['id']}")
                judge_key = decrypt_secret(judge_ep.api_key_encrypted) if judge_ep.api_key_encrypted else ""
                judge_client = LLMClient(judge_snap["base_url"], judge_key, judge_snap["model"],
                                         endpoint_id=judge_snap["id"], rpm=judge_snap.get("rpm_limit"))

        graders = [(g, build_grader(g["type"], g["config"], judge_client)) for g in snap["graders"]]
        rule_graders = [(g, impl) for g, impl in graders if g["type"] == "rule"]
        other_graders = [(g, impl) for g, impl in graders if g["type"] != "rule"]

        async def score_one(gen: Generation):
            sample = samples[gen.sample_id]
            output = await storage.get_text(storage.key_from_uri(gen.raw_output_uri))
            outcomes: list[EvalResult] = []
            veto = False
            for g, impl in rule_graders:
                existing = already_scored.get((gen.id, g["grader_id"]))
                if existing is not None:
                    # 重放时跳过已评规则，但要记住它的 passed 决定 veto
                    if not existing.passed:
                        veto = True
                    continue
                oc = await impl.grade(sample.input, sample.reference, output)
                outcomes.append(EvalResult(generation_id=gen.id, task_id=task_id,
                                           grader_id=g["grader_id"], grader_version=g["version"],
                                           score=oc.score, passed=oc.passed,
                                           error=oc.error, detail=oc.detail))
                if not oc.passed:
                    veto = True
            if not veto:
                for g, impl in other_graders:
                    if (gen.id, g["grader_id"]) in already_scored:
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

        arq_queue = await queue.get_queue()
        await arq_queue.enqueue_job("aggregate_task", task_id)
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
            # 报告与门禁共用同一取数 + 聚合入口，保证两处分数一致
            scores = await load_task_scores(session, task)
            per_sample, missing = scores["per_sample"], scores["missing"]
            result_rows, failed_runs = scores["result_rows"], scores["failed_runs"]

            # by_grader 置信区间：先按样本求均值，再 bootstrap —— 否则多轮结果被当成独立样本
            # 把 n 放大，CI 偏窄
            by_grader_samples: dict[str, list[float]] = {}
            for sid, run, gid, gtype, score, passed, err in result_rows:
                if err:
                    continue
                by_grader_samples.setdefault(gid, {}).setdefault(sid, []).append(score)
            by_grader = {gid: bootstrap_ci(
                [sum(scores) / len(scores) for scores in sample_scores.values()])
                for gid, sample_scores in by_grader_samples.items()}

            # 规则一票否决次数（只计 valid 规则）
            veto_count = sum(1 for _, _, gid, gtype, _s, passed, err in result_rows
                             if err == "" and gtype == "rule" and not passed)
            grader_errors = sum(1 for r in result_rows if r[6])

            # 高方差 = 同一评分器在同一样本多次 run 间的极差（规则 0/1 不参与）
            variance = per_grader_run_variance(result_rows)
            # 只统计分差超过阈值的样本（修复：此前把该评分器的全部样本都计入了 count）
            high_variance = {gid: [r for r in ranges if r > 0.3] for gid, ranges in variance.items()}
            high_variance = {gid: r for gid, r in high_variance.items() if r}

            metrics = {
                "overall": bootstrap_ci(list(per_sample.values())) if per_sample else bootstrap_ci([]),
                "by_grader": by_grader,
                "rule_veto_count": veto_count,
                "grader_errors": grader_errors,
                "generation_failures": len(failed_runs),
                "missing_runs": sum(missing.values()),
                "missing_per_sample": missing,
                "high_variance": {gid: {"count": len(r), "max_range": round(max(r), 4)}
                                  for gid, r in high_variance.items()},
                "cost_stats": task.cost_stats,
            }

            # 幂等：重放前清掉旧报告（同一 task_id 只保留最新报告）
            existing_report = (await session.execute(
                select(Report).where(Report.task_id == task_id))).scalars().all()
            for r in existing_report:
                await session.delete(r)

            report = Report(task_id=task_id, metrics=metrics)
            report.html_uri = await storage.put_text(
                f"tasks/{task_id}/report.html", _render_report_html(task, metrics),
                content_type="text/html")
            session.add(report)
            task.status, task.phase = "done", "done"
            task.progress = 1.0
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
        logger.info("task=%s 聚合完成 overall=%.4f missing=%d",
                    task_id, metrics["overall"]["mean"], sum(missing.values()))
        if (task.config_snapshot or {}).get("gate_baseline_id"):
            try:
                arq_queue = await queue.get_queue()
                await arq_queue.enqueue_job("run_auto_gate", task_id)
            except Exception:  # 报告已经产出，门禁入队失败不能把任务改成 failed
                logger.exception("task=%s 自动门禁入队失败", task_id)
        return "done"
    except Exception as exc:
        return await _fail_task(task_id, "aggregate", exc)


def _render_report_html(task: EvalTask, metrics: dict) -> str:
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
<p>口径：规则一票否决记 0；质量分按权重加权；推理失败记 0；评分器错误与缺失轮次不计入均值。</p>
<h2>分评分器</h2>
<table><tr><th>评分器</th><th>均值</th><th>95% CI</th><th>样本数</th></tr>{rows}</table>
<p>规则一票否决：{metrics['rule_veto_count']} ｜ 评分器错误：{metrics['grader_errors']} ｜
推理失败：{metrics['generation_failures']} ｜ 缺失轮次（评分器异常跳过）：{metrics['missing_runs']} ｜
高方差：{hv_text}</p>
</body></html>"""


class WorkerSettings:
    functions = [run_generation, run_generation_shard, run_scoring, aggregate_task, run_auto_gate]
    # 每 5 分钟补一次漏掉的自动门禁（入队丢失、执行者中途挂掉）
    cron_jobs = [cron(sweep_auto_gates, minute=set(range(0, 60, 5)), run_at_startup=True)]
    redis_settings = queue.arq_settings()
    max_jobs = 20
    job_timeout = 3600
