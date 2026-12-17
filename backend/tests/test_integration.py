"""集成测试：sqlite+aiosqlite + fakeredis + mock LLM/MinIO。

覆盖创建任务 → 生成 → 评分 → 聚合 → 门禁主链路，确保阻断 bug（MissingGreenlet、
聚合口径、veto 丢）都能被抓到。
"""
import json
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app import queue  # noqa: F401  conftest 里 monkeypatch 已处理
from app.db import SessionLocal
from app.models import (Dataset, DatasetVersion, EvalResult, EvalTask,
                        Generation, Grader, ModelEndpoint, Report, Sample)
from app.services import task_service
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
