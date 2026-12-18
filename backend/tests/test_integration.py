"""集成测试：sqlite+aiosqlite + fakeredis + mock LLM/MinIO。

覆盖创建任务 → 生成 → 评分 → 聚合 → 门禁主链路，确保阻断 bug（MissingGreenlet、
聚合口径、veto 丢）都能被抓到。
"""
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app import queue  # noqa: F401  conftest 里 monkeypatch 已处理
from app.db import SessionLocal
from app.models import (Dataset, DatasetVersion, EvalTask,
                        Generation, Grader, ModelEndpoint, Report, Sample)
from app.services import task_service
from app.gate import run_auto_gate, sweep_auto_gates
from app.worker import run_generation, run_generation_shard, run_scoring, aggregate_task


def _uuid() -> str:
    return uuid.uuid4().hex


@pytest_asyncio.fixture
async def seed(db_session):
    """在 DB 里建：数据集 + 版本 + 样本 + 端点 + 规则评分器。"""
    ds = Dataset(name=f"test-{_uuid()}", type="qa")
    db_session.add(ds)
    await db_session.flush()

    ver = DatasetVersion(dataset_id=ds.id, version=1, sample_count=2)
    db_session.add(ver)
    await db_session.flush()

    db_session.add_all([
        Sample(version_id=ver.id, input={"question": "1+1=?"}, reference={"answer": "2"}),
        Sample(version_id=ver.id, input={"question": "2+2=?"}, reference={"answer": "4"}),
    ])

    ep = ModelEndpoint(name=f"ep-{_uuid()}", base_url="http://test", model="mock")
    db_session.add(ep)
    await db_session.flush()

    grader = Grader(name=f"g-{_uuid()}", type="rule", version=1,
                    config={"must_not_match": ["ERROR"]})
    db_session.add(grader)
    await db_session.commit()

    return {"dataset": ds, "version": ver, "endpoint": ep, "grader": grader}


@pytest.mark.asyncio
async def test_create_task_no_missing_greenlet(seed, db_session):
    """阻断 bug 1：build_snapshot 读 version.dataset.mask_outbound 不能 MissingGreenlet。"""
    from app.schemas import EvalTaskCreate, TaskGraderIn
    req = EvalTaskCreate(
        name="t", dataset_version_id=seed["version"].id,
        endpoint_id=seed["endpoint"].id,
        graders=[TaskGraderIn(grader_id=seed["grader"].id, weight=1.0)],
    )
    task = await task_service.create_task(db_session, req, idem_key=None)
    assert task.status == "pending"


@pytest.mark.asyncio
async def test_full_pipeline_through_worker(seed, db_session):
    """完整主链路：run_generation → shard → scoring → aggregate → 门禁。"""
    from app.schemas import EvalTaskCreate, TaskGraderIn
    req = EvalTaskCreate(
        name="t", dataset_version_id=seed["version"].id,
        endpoint_id=seed["endpoint"].id, n_runs=2,
        graders=[TaskGraderIn(grader_id=seed["grader"].id, weight=1.0)],
    )
    task = await task_service.create_task(db_session, req, idem_key=None)
    assert task.status == "pending"

    await run_generation({}, task.id)
    async with SessionLocal() as s:
        t = await s.get(EvalTask, task.id)
        assert t.status == "running"

    await run_generation_shard({}, task.id, 0)
    async with SessionLocal() as s:
        gens = (await s.execute(
            select(Generation).where(Generation.task_id == task.id))).scalars().all()
        assert len(gens) == 4
        assert all(g.error == "" for g in gens)
        t = await s.get(EvalTask, task.id)
        assert t.phase == "score"

    await run_scoring({}, task.id, None)
    await aggregate_task({}, task.id)

    async with SessionLocal() as s:
        t = await s.get(EvalTask, task.id)
        assert t.status == "done"
        r = (await s.execute(select(Report).where(Report.task_id == task.id))).scalar_one()
        assert "overall" in r.metrics
        assert r.metrics["generation_failures"] == 0


# ===================== 第三轮审阅补充：恢复 / 限流 / 纯规则任务 =====================

from fastapi import HTTPException  # noqa: E402

from app import sampling  # noqa: E402
from app import worker as w  # noqa: E402
from app.llm import RateLimited  # noqa: E402

_JOBS = {"run_generation": run_generation, "run_generation_shard": run_generation_shard,
         "run_scoring": run_scoring, "aggregate_task": aggregate_task, "run_auto_gate": run_auto_gate,
         "sweep_auto_gates": sweep_auto_gates}


async def _drain(jobs, max_steps=200):
    """模拟 arq：按入队顺序执行，直到队列为空。返回执行过的作业名列表。"""
    ran = []
    for _ in range(max_steps):
        if not jobs:
            return ran
        name, *args = jobs.pop(0)
        ran.append(name)
        await _JOBS[name]({}, *args)
    raise AssertionError(f"作业没有收敛: {ran[-10:]}")


class _Ok:
    async def chat(self, messages, params=None):
        class R:
            content = "42"; tokens_used = 5; latency_ms = 0.0
            system_fingerprint = ""; served_model_version = ""
        return R()


async def _seed_n(n_samples: int):
    async with SessionLocal() as s:
        ds = Dataset(name=f"d-{_uuid()}"); s.add(ds); await s.flush()
        ver = DatasetVersion(dataset_id=ds.id, version=1); s.add(ver); await s.flush()
        s.add_all([Sample(version_id=ver.id, input={"question": f"q{i}"}, reference={"answer": "a"})
                   for i in range(n_samples)])
        ep = ModelEndpoint(name=f"e-{_uuid()}", base_url="http://x", model="m"); s.add(ep)
        g = Grader(name=f"g-{_uuid()}", type="rule", version=1, config={"must_not_match": ["ERROR"]})
        s.add(g)
        await s.commit()
        return ver.id, ep.id, g.id


async def _create(ver, ep, g, **kw) -> str:
    from app.schemas import EvalTaskCreate, TaskGraderIn
    async with SessionLocal() as s:
        req = EvalTaskCreate(name="t", dataset_version_id=ver, endpoint_id=ep,
                             graders=[TaskGraderIn(grader_id=g)], **kw)
        return (await task_service.create_task(s, req, None)).id


async def _metrics(task_id):
    async with SessionLocal() as s:
        t = await s.get(EvalTask, task_id)
        r = (await s.execute(select(Report).where(Report.task_id == task_id))).scalar_one_or_none()
        return t, (r.metrics if r else None)


async def test_rule_only_task_has_scores(jobs):
    """纯规则任务：总分必须有样本、全对时均值 1.0（修复前 n=0，门禁永远样本不足）。"""
    ver, ep, g = await _seed_n(3)
    tid = await _create(ver, ep, g, n_runs=2)
    await _drain(jobs)
    t, m = await _metrics(tid)
    assert t.status == "done"
    assert m["overall"]["n"] == 3 and m["overall"]["mean"] == 1.0
    assert m["missing_runs"] == 0


async def test_rule_only_baseline_gate_works(jobs):
    """纯规则任务可以做门禁（修复前 INSUFFICIENT_OVERLAP）。"""
    from app.api.baselines import check_regression
    from app.models import Baseline
    from app.schemas import BaselineCheckRequest
    from app.security import Principal
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g); await _drain(jobs)
    cand = await _create(ver, ep, g); await _drain(jobs)
    async with SessionLocal() as s:
        bl = Baseline(name=f"bl-{_uuid()}", task_id=base, thresholds={"effect_threshold": 0.03})
        s.add(bl); await s.commit()
        out = await check_regression(bl.id, BaselineCheckRequest(candidate_task_id=cand), s,
                                     Principal(username="service", kind="service"))
    assert out["pass"] is True and out["comparison"]["n"] == 30


async def test_rate_limited_is_retried_not_zeroed(jobs, monkeypatch):
    """限流不是模型失败：自动重试后全部答对，均值必须是 1.0（修复前 0.5）。"""
    calls = {"n": 0}

    class FlakyRL(_Ok):
        async def chat(self, messages, params=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RateLimited("queue full")
            return await super().chat(messages, params)

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **k: FlakyRL())
    ver, ep, g = await _seed_n(2)
    tid = await _create(ver, ep, g)
    ran = await _drain(jobs)
    assert ran.count("run_generation_shard") == 2  # 第一轮 + 限流重试一轮
    t, m = await _metrics(tid)
    assert t.status == "done"
    assert m["overall"]["n"] == 2 and m["overall"]["mean"] == 1.0
    assert m["generation_failures"] == 0


async def test_rate_limit_retries_exhausted_pauses(jobs, monkeypatch):
    class AlwaysRL:
        async def chat(self, messages, params=None):
            raise RateLimited("queue full")

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **k: AlwaysRL())
    ver, ep, g = await _seed_n(1)
    tid = await _create(ver, ep, g)
    ran = await _drain(jobs)
    assert ran.count("run_generation_shard") == w.MAX_RATE_LIMIT_RETRIES + 1
    t, m = await _metrics(tid)
    assert t.status == "paused" and "限流" in t.error and m is None


async def test_resume_does_not_score_early(jobs, monkeypatch):
    """resume 后只跑完部分分片时不能进入评分（修复前上一轮的完成标记会让评分提前开始）。"""
    monkeypatch.setattr(w, "SHARD_SIZE", 1)
    monkeypatch.setattr(sampling, "SHARD_SIZE", 1)
    ver, ep, g = await _seed_n(2)
    tid = await _create(ver, ep, g, budget_tokens=1)  # 每次调用 5 token → 第一次就触发护栏
    await _drain(jobs)
    t, _ = await _metrics(tid)
    assert t.status == "paused"

    async with SessionLocal() as s:
        await task_service.resume_task(s, tid, new_budget=10_000)
    assert [j[0] for j in jobs] == ["run_generation_shard", "run_generation_shard"]
    first = jobs.pop(0)
    await run_generation_shard({}, *first[1:])
    assert "run_scoring" not in [j[0] for j in jobs]  # 另一个分片还没跑，不能评分
    async with SessionLocal() as s:
        assert (await s.get(EvalTask, tid)).phase == "generate"

    await _drain(jobs)
    t, m = await _metrics(tid)
    assert t.status == "done" and m["overall"]["n"] == 2 and m["overall"]["mean"] == 1.0
    assert t.cost_stats["tokens_used"] == 10  # 累计用量，resume 不清零


async def test_resume_without_bigger_budget_rejected(jobs):
    ver, ep, g = await _seed_n(2)
    tid = await _create(ver, ep, g, budget_tokens=1)
    await _drain(jobs)
    async with SessionLocal() as s:
        with pytest.raises(HTTPException) as ei:
            await task_service.resume_task(s, tid)
    assert ei.value.status_code == 409


async def test_resume_retries_failed_generation(jobs, monkeypatch):
    """resume 会重试失败的调用（修复前重试会撞唯一约束，任务直接 failed）。"""
    class Boom:
        async def chat(self, messages, params=None):
            raise RuntimeError("500 boom")

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **k: Boom())
    ver, ep, g = await _seed_n(1)
    tid = await _create(ver, ep, g)
    await _drain(jobs)
    async with SessionLocal() as s:
        t = await s.get(EvalTask, tid)
        assert t.status == "failed"  # 100% 失败率
        t.status = "paused"  # 模拟人工排查后允许续跑
        await s.commit()

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **k: _Ok())
    async with SessionLocal() as s:
        await task_service.resume_task(s, tid)
    await _drain(jobs)
    t, m = await _metrics(tid)
    assert t.status == "done", t.error
    assert m["overall"]["mean"] == 1.0 and m["generation_failures"] == 0


async def test_idempotency_timeout_keeps_first_request_key(jobs, monkeypatch, fake_redis):
    """等待超时返回 409，但不能删掉先到请求的占位键。"""
    from app.schemas import EvalTaskCreate, TaskGraderIn
    import asyncio as _a

    async def no_sleep(_):
        return None
    monkeypatch.setattr(_a, "sleep", no_sleep)
    await fake_redis.set("idem:k1", "creating")
    ver, ep, g = await _seed_n(1)
    async with SessionLocal() as s:
        with pytest.raises(HTTPException) as ei:
            await task_service.create_task(
                s, EvalTaskCreate(dataset_version_id=ver, endpoint_id=ep,
                                  graders=[TaskGraderIn(grader_id=g)]), "k1")
    assert ei.value.status_code == 409
    assert await fake_redis.get("idem:k1") == "creating"


async def test_load_task_scores_excludes_rate_limited(jobs):
    """聚合层兜底：即使库里残留限流记录，也只单列，不按推理失败记 0。"""
    from app.aggregation import RATE_LIMITED_PREFIX, load_task_scores
    ver, ep, g = await _seed_n(2)
    tid = await _create(ver, ep, g)
    async with SessionLocal() as s:
        sids = [x.id for x in (await s.execute(
            select(Sample).where(Sample.version_id == ver).order_by(Sample.id))).scalars()]
        s.add_all([
            Generation(task_id=tid, sample_id=sids[0], run_index=0, error=f"{RATE_LIMITED_PREFIX} x"),
            Generation(task_id=tid, sample_id=sids[1], run_index=0, error="500 boom"),
        ])
        await s.commit()
        out = await load_task_scores(s, await s.get(EvalTask, tid))
    assert out["failed_runs"] == [(sids[1], 0)]
    assert out["rate_limited_runs"] == [(sids[0], 0)]
    assert out["per_sample"] == {sids[1]: 0.0}


async def test_high_variance_counts_only_unstable_samples(jobs, monkeypatch):
    """高方差只统计跨轮分差 > 0.3 的样本（修复前把该评分器的全部样本都计进去）。"""
    from app.models import Grader as G

    class Alternating(_Ok):
        n = 0

        async def chat(self, messages, params=None):
            r = await super().chat(messages, params)
            q = messages[-1]["content"]
            Alternating.n += q == "q0"  # 只数 q0：as_completed 启动顺序不固定，数全部调用会偶发失败
            # 只有 q0 两轮输出差异巨大，其余样本两轮一致
            r.content = ("a" if Alternating.n % 2 else "zzzzzzzz") if q == "q0" else "a"
            return r

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **k: Alternating())
    from app import storage

    outputs = {}

    async def put_text(key, text, content_type="text/plain"):
        outputs[key] = text
        return f"s3://fake/{key}"

    async def get_text(key):
        return outputs.get(key, "")

    monkeypatch.setattr(storage, "put_text", put_text)
    monkeypatch.setattr(storage, "get_text", get_text)
    ver, ep, _ = await _seed_n(3)
    async with SessionLocal() as s:
        sim = G(name=f"sim-{_uuid()}", type="similarity", version=1, config={})
        s.add(sim)
        await s.commit()
        gid = sim.id
    tid = await _create(ver, ep, gid, n_runs=2)
    await _drain(jobs)
    _, m = await _metrics(tid)
    assert m["high_variance"][gid]["count"] == 1
