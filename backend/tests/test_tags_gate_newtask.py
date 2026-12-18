"""新建任务所需接口、按标签切片、任务完成后的自动门禁与通知。"""
import json
import uuid

import httpx
import pytest
from sqlalchemy import select

from app import notify
from app import worker as w
from app.config import get_settings
from app.db import SessionLocal
from app.gate import run_auto_gate
from app.models import Baseline, BaselineCheck, DatasetVersion, EvalTask, Sample
from test_console_api import SERVICE, client  # noqa: F401  复用 fixture
from test_integration import _create, _drain, _seed_n


class _Says:
    def __init__(self, text):
        self.text = text

    async def chat(self, messages, params=None):
        class R:
            tokens_used = 5; latency_ms = 0.0; system_fingerprint = ""; served_model_version = ""
        r = R()
        r.content = self.text
        return r


@pytest.fixture
def outputs(monkeypatch):
    """让生成产物真的可读：默认的假存储读回空串，评分器看不到模型输出。"""
    from app import storage
    store: dict[str, str] = {}

    async def put_text(key, text, content_type="text/plain"):
        store[key] = text
        return f"s3://fake/{key}"

    async def get_text(key):
        return store.get(key, "")

    monkeypatch.setattr(storage, "put_text", put_text)
    monkeypatch.setattr(storage, "get_text", get_text)
    return store


@pytest.fixture
def sent(monkeypatch):
    """截获 Webhook 请求；默认按飞书格式、对方返回成功。"""
    class Calls(list):
        reply: dict

    calls = Calls()
    s = get_settings()
    monkeypatch.setattr(s, "notify_webhook_url", "https://hook.example/robot/secret-token")
    monkeypatch.setattr(s, "notify_webhook_kind", "feishu")
    monkeypatch.setattr(s, "console_base_url", "https://eval.example.com/")
    reply = {"body": {"code": 0}}

    def handler(request: httpx.Request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=reply["body"])

    real = httpx.AsyncClient
    monkeypatch.setattr(notify.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    calls.reply = reply
    return calls


async def _baseline_for(task_id: str) -> str:
    async with SessionLocal() as s:
        bl = Baseline(name=f"bl-{uuid.uuid4().hex}", task_id=task_id, thresholds={"effect_threshold": 0.03})
        s.add(bl)
        await s.commit()
        return bl.id


async def _checks(task_id: str) -> list[BaselineCheck]:
    async with SessionLocal() as s:
        return list((await s.execute(select(BaselineCheck).where(
            BaselineCheck.candidate_task_id == task_id))).scalars())


# ---------------- 自动门禁 ----------------

async def test_auto_gate_fail_notifies(client, jobs, monkeypatch, sent, outputs):  # noqa: F811
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g)
    await _drain(jobs)
    bid = await _baseline_for(base)

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **k: _Says("ERROR"))  # 规则全部否决
    cand = await _create(ver, ep, g, gate_baseline_id=bid)
    ran = await _drain(jobs)
    assert ran[-1] == "run_auto_gate"

    [check] = await _checks(cand)
    assert check.passed is False and check.triggered_by == "auto" and check.baseline_task_id == base
    [msg] = sent
    text = msg["content"]["text"]
    assert msg["msg_type"] == "text" and "门禁未通过" in text and "−1.000" in text
    assert f"https://eval.example.com/baselines/{bid}?check={check.id}" in text

    view = (await client.get(f"/api/v1/eval-tasks/{cand}", headers=SERVICE)).json()
    assert view["gate_baseline_id"] == bid
    listed = (await client.get(f"/api/v1/eval-tasks/{cand}/gate-checks", headers=SERVICE)).json()
    assert [c["id"] for c in listed] == [check.id] and listed[0]["pass"] is False

    # 重放幂等：不会重复落库、重复通知
    assert await run_auto_gate({}, cand) == "already-handled"
    assert len(await _checks(cand)) == 1 and len(sent) == 1


async def test_auto_gate_pass_is_quiet_by_default(jobs, monkeypatch, sent):
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g)
    await _drain(jobs)
    bid = await _baseline_for(base)
    cand = await _create(ver, ep, g, gate_baseline_id=bid)
    await _drain(jobs)
    [check] = await _checks(cand)
    assert check.passed is True and sent == []

    monkeypatch.setattr(get_settings(), "notify_on_pass", True)
    monkeypatch.setattr(get_settings(), "notify_webhook_kind", "dingtalk")
    async with SessionLocal() as s:
        task, bl = await s.get(EvalTask, cand), await s.get(Baseline, bid)
        assert await notify.gate_result(task, bl, check) is True
    assert sent[-1]["msgtype"] == "text" and "门禁通过" in sent[-1]["text"]["content"]

    sent.reply["body"] = {"errcode": 310000, "errmsg": "keywords not in content"}  # 机器人拒收
    async with SessionLocal() as s:
        assert await notify.gate_result(await s.get(EvalTask, cand), await s.get(Baseline, bid), check) is False


async def test_auto_gate_skipped_when_baseline_moves(jobs, sent):
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g)
    other_ver, ep2, g2 = await _seed_n(30)
    moved = await _create(other_ver, ep2, g2)
    await _drain(jobs)
    bid = await _baseline_for(base)
    cand = await _create(ver, ep, g, gate_baseline_id=bid)
    async with SessionLocal() as s:  # 任务跑完前，基线被换成了另一个数据集版本
        (await s.get(Baseline, bid)).task_id = moved
        await s.commit()
    await _drain(jobs)
    assert await _checks(cand) == []
    assert "门禁未执行" in sent[-1]["content"]["text"] and "数据集版本" in sent[-1]["content"]["text"]


async def test_notify_failure_never_breaks_gate(jobs, monkeypatch):
    monkeypatch.setattr(get_settings(), "notify_webhook_url", "http://127.0.0.1:9/unreachable")
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g)
    await _drain(jobs)
    cand = await _create(ver, ep, g, gate_baseline_id=await _baseline_for(base))
    await _drain(jobs)
    assert len(await _checks(cand)) == 1


async def test_gate_baseline_validated_on_create(client, jobs):  # noqa: F811
    ver, ep, g = await _seed_n(3)
    base = await _create(ver, ep, g)
    await _drain(jobs)
    bid = await _baseline_for(base)
    body = {"dataset_version_id": ver, "endpoint_id": ep, "graders": [{"grader_id": g}]}

    r = await client.post("/api/v1/eval-tasks", json={**body, "tier": "smoke", "gate_baseline_id": bid},
                          headers=SERVICE)
    assert r.status_code == 422 and r.json()["detail"]["error"]["code"] == "GATE_BASELINE_MISMATCH"
    r = await client.post("/api/v1/eval-tasks", json={**body, "gate_baseline_id": "nope"}, headers=SERVICE)
    assert r.status_code == 422
    r = await client.post("/api/v1/eval-tasks", json={**body, "n_runs": 0}, headers=SERVICE)
    assert r.status_code == 422

    ok = await client.post("/api/v1/eval-tasks", json={**body, "gate_baseline_id": bid},
                           headers={**SERVICE, "Idempotency-Key": uuid.uuid4().hex})
    assert ok.status_code == 201 and ok.json()["gate_baseline_id"] == bid
    await _drain(jobs)
    tid = ok.json()["id"]
    clone = (await client.post(f"/api/v1/eval-tasks/{tid}:clone", headers=SERVICE)).json()
    assert clone["gate_baseline_id"] == bid  # 再跑一次沿用自动门禁
    rescore = (await client.post(f"/api/v1/eval-tasks/{tid}:rescore",
                                 json={"graders": [{"grader_id": g}]}, headers=SERVICE)).json()
    assert rescore["gate_baseline_id"] is None  # 换评分器的重评分不做门禁


# ---------------- 新建任务页的选项接口 ----------------

async def test_option_lists(client, jobs):  # noqa: F811
    ver, ep, g = await _seed_n(2)
    async with SessionLocal() as s:
        ds_id = (await s.get(DatasetVersion, ver)).dataset_id
    ds = (await client.get("/api/v1/datasets", headers=SERVICE)).json()["items"]
    assert any(d["id"] == ds_id for d in ds)
    vers = (await client.get(f"/api/v1/datasets/{ds_id}/versions", headers=SERVICE)).json()["items"]
    assert vers[0]["id"] == ver and vers[0]["created_at"]
    eps = (await client.get("/api/v1/model-endpoints", headers=SERVICE)).json()["items"]
    assert any(e["id"] == ep and e["has_key"] is False for e in eps)
    gs = (await client.get("/api/v1/graders", headers=SERVICE)).json()["items"]
    assert any(x["id"] == g and x["type"] == "rule" for x in gs)
    tiers = (await client.get("/api/v1/settings/tiers", headers=SERVICE)).json()
    assert tiers["smoke_sample_size"] == get_settings().smoke_sample_size


# ---------------- 按标签切片 ----------------

async def _tag(ver: str, tag_list) -> list[str]:
    async with SessionLocal() as s:
        rows = (await s.execute(select(Sample).where(Sample.version_id == ver).order_by(Sample.id))).scalars().all()
        for smp, tags in zip(rows, tag_list):
            smp.tags = tags
        await s.commit()
        return [x.id for x in rows]


async def test_task_slices_and_sample_filter(client, jobs):  # noqa: F811
    ver, ep, g = await _seed_n(5)
    await _tag(ver, [{"type": "退款"}, {"type": "退款", "lang": ["zh", "en"]}, {"type": "物流"},
                     {"type": "", "lang": "zh"}, {}])
    tid = await _create(ver, ep, g)
    await _drain(jobs)
    body = (await client.get(f"/api/v1/eval-tasks/{tid}/slices", headers=SERVICE)).json()
    assert [t["key"] for t in body["tags"]] == ["type", "lang"] and body["tag"] == "type"
    assert [(x["value"], x["n"]) for x in body["slices"]] == [("退款", 2), ("物流", 1), (None, 2)]
    assert body["slices"][0]["mean"] == 1.0

    lang = (await client.get(f"/api/v1/eval-tasks/{tid}/slices", params={"tag": "lang"}, headers=SERVICE)).json()
    assert {x["value"]: x["n"] for x in lang["slices"]} == {"zh": 2, "en": 1, None: 3}

    for value, n in (("退款", 2), ("zh", 0), ("", 2)):
        page = (await client.get(f"/api/v1/eval-tasks/{tid}/samples",
                                 params={"tag": "type", "tag_value": value}, headers=SERVICE)).json()
        assert page["total"] == n, value
    empty = (await client.get(f"/api/v1/eval-tasks/{tid}/slices", params={"tag": "none"}, headers=SERVICE)).json()
    assert [(x["value"], x["n"]) for x in empty["slices"]] == [(None, 5)]


async def test_compare_slices(client, jobs, monkeypatch, outputs):  # noqa: F811
    ver, ep, g = await _seed_n(6)
    await _tag(ver, [{"type": "a"}] * 3 + [{"type": "b"}] * 3)
    a = await _create(ver, ep, g)
    await _drain(jobs)

    class Half(_Says):  # 只有 q0..q2 答错
        async def chat(self, messages, params=None):
            r = await super().chat(messages, params)
            r.content = "ERROR" if messages[-1]["content"] in ("q0", "q1", "q2") else "ok"
            return r

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a_, **k: Half(""))
    b = await _create(ver, ep, g)
    await _drain(jobs)
    async with SessionLocal() as s:  # q0..q2 对应的标签
        bad = {x.id for x in (await s.execute(select(Sample).where(
            Sample.version_id == ver, Sample.input["question"].as_string().in_(["q0", "q1", "q2"])))).scalars()}
        rows = (await s.execute(select(Sample).where(Sample.version_id == ver))).scalars().all()
        expect = {}
        for smp in rows:
            expect.setdefault(smp.tags["type"], []).append(0.0 if smp.id in bad else 1.0)

    r = await client.get("/api/v1/compare/slices", params={"task_ids": f"{a},{b}"}, headers=SERVICE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tag"] == "type" and body["vs_task_id"] == b
    for sl in body["slices"]:
        vals = expect[sl["value"]]
        assert sl["n"] == 3 and sl["anchor"]["mean"] == 1.0
        assert sl["other"]["mean"] == pytest.approx(sum(vals) / 3, abs=1e-4)
        assert sl["diff"]["mean_diff"] == pytest.approx(sum(vals) / 3 - 1, abs=1e-4)
    bad_vs = await client.get("/api/v1/compare/slices", params={"task_ids": f"{a},{b}", "vs": a}, headers=SERVICE)
    assert bad_vs.status_code == 422


# ---------------- 自动门禁：抢占、跳过记录、补漏 ----------------

async def _run(task_id: str):
    from app.models import AutoGateRun
    async with SessionLocal() as s:
        return await s.get(AutoGateRun, task_id)


async def _gated_pair(jobs):
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g)
    await _drain(jobs)
    bid = await _baseline_for(base)
    cand = await _create(ver, ep, g, gate_baseline_id=bid)
    return cand, bid


async def test_concurrent_auto_gate_runs_once(jobs, sent):
    import asyncio
    cand, _ = await _gated_pair(jobs)
    # 跑完生成 / 评分 / 聚合，但先把聚合入队的门禁作业拿出来，自己并发执行
    while jobs:
        name, *args = jobs.pop(0)
        if name == "run_auto_gate":
            continue
        from test_integration import _JOBS
        await _JOBS[name]({}, *args)
    assert (await _run(cand)).status == "pending"
    results = await asyncio.gather(*(run_auto_gate({}, cand) for _ in range(4)))
    assert sorted(results).count("already-handled") == 3
    [check] = await _checks(cand)
    assert check.passed and sent == []  # 通过默认不通知；结论只落一次
    run = await _run(cand)
    assert run.status == "done" and run.check_id == (await _checks(cand))[0].id and run.attempts == 1


async def test_skip_reason_persisted_without_webhook(client, jobs):  # noqa: F811
    ver, ep, g = await _seed_n(30)
    base = await _create(ver, ep, g)
    other_ver, ep2, g2 = await _seed_n(30)
    moved = await _create(other_ver, ep2, g2)
    await _drain(jobs)
    bid = await _baseline_for(base)
    cand = await _create(ver, ep, g, gate_baseline_id=bid)
    view = (await client.get(f"/api/v1/eval-tasks/{cand}/auto-gate", headers=SERVICE)).json()
    assert view["status"] == "pending" and view["check"] is None
    async with SessionLocal() as s:
        (await s.get(Baseline, bid)).task_id = moved
        await s.commit()
    await _drain(jobs)  # 没配 Webhook，原因只能从接口看到
    view = (await client.get(f"/api/v1/eval-tasks/{cand}/auto-gate", headers=SERVICE)).json()
    assert view["status"] == "skipped" and "数据集版本" in view["reason"] and view["baseline_name"]
    plain = await _create(ver, ep, g)
    assert (await client.get(f"/api/v1/eval-tasks/{plain}/auto-gate", headers=SERVICE)).json() is None


async def test_sweeper_recovers_lost_and_stale(client, jobs):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    from app.gate import sweep_auto_gates
    cand, _ = await _gated_pair(jobs)
    from test_integration import _JOBS
    while jobs:  # 模拟门禁作业入队丢失
        name, *args = jobs.pop(0)
        if name != "run_auto_gate":
            await _JOBS[name]({}, *args)
    assert await sweep_auto_gates({}) == 0  # 刚完成，还在宽限期内
    old = datetime.now(timezone.utc) - timedelta(minutes=30)
    async with SessionLocal() as s:
        (await s.get(EvalTask, cand)).finished_at = old
        await s.commit()
    assert await sweep_auto_gates({}) >= 1
    await _drain(jobs)
    assert (await _run(cand)).status == "done" and len(await _checks(cand)) == 1

    # 执行者中途挂掉：running 一直不结束
    cand2, _ = await _gated_pair(jobs)
    while jobs:
        name, *args = jobs.pop(0)
        if name != "run_auto_gate":
            await _JOBS[name]({}, *args)
    from app.models import AutoGateRun
    async with SessionLocal() as s:
        r = await s.get(AutoGateRun, cand2)
        r.status, r.updated_at, r.attempts = "running", datetime.now(timezone.utc) - timedelta(minutes=3), 1
        await s.commit()
    assert await run_auto_gate({}, cand2) == "already-handled"  # 还没超时，不抢
    async with SessionLocal() as s:
        (await s.get(AutoGateRun, cand2)).updated_at = old
        await s.commit()
    await sweep_auto_gates({})
    await _drain(jobs)
    r = await _run(cand2)
    assert r.status == "done" and r.attempts == 2 and len(await _checks(cand2)) == 1


# ---------------- 幂等键、保留用户名 ----------------

async def test_idempotency_key_bound_to_body(client, jobs):  # noqa: F811
    ver, ep, g = await _seed_n(2)
    body = {"dataset_version_id": ver, "endpoint_id": ep, "graders": [{"grader_id": g}]}
    h = {**SERVICE, "Idempotency-Key": uuid.uuid4().hex}
    a = await client.post("/api/v1/eval-tasks", json=body, headers=h)
    b = await client.post("/api/v1/eval-tasks", json={**body}, headers=h)
    assert a.status_code == b.status_code == 201 and a.json()["id"] == b.json()["id"]
    c = await client.post("/api/v1/eval-tasks", json={**body, "n_runs": 2}, headers=h)
    assert c.status_code == 422 and c.json()["detail"]["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


async def test_reserved_usernames_cannot_log_in(client):  # noqa: F811
    from app.security import issue_jwt
    for name in ("auto", "service"):
        token, _ = issue_jwt(name)
        r = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, name


# ---------------- 任务失败 / 暂停通知 ----------------

async def test_failed_and_paused_notify_once(jobs, sent):
    ver, ep, g = await _seed_n(3)
    tid = await _create(ver, ep, g)
    for _ in range(3):  # 多个分片同时失败
        await w._fail_task(tid, "score", RuntimeError("boom"))
    failed = [m for m in sent if "任务失败" in m["content"]["text"]]
    assert len(failed) == 1 and "boom" in failed[0]["content"]["text"]

    paused = await _create(ver, ep, g, budget_tokens=1)  # 第一次调用就触发成本护栏
    await _drain(jobs)
    msgs = [m["content"]["text"] for m in sent if "暂停" in m["content"]["text"]]
    assert len(msgs) == 1 and "成本护栏" in msgs[0] and f"/tasks/{paused}" in msgs[0]
