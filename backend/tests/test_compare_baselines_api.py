"""多任务对比与基线审批 / 门禁历史接口。"""
import uuid

import pytest
from sqlalchemy import select

from app.aggregation import load_task_scores
from app.db import SessionLocal
from app.models import Dataset, DatasetVersion, EvalResult, EvalTask, Generation, Grader
from test_console_api import SERVICE, _done_task, _login, client  # noqa: F401  复用 fixture
from test_integration import _create, _drain, _seed_n


async def _scored_tasks(jobs, n: int, *score_fns) -> tuple[list[str], list[str]]:
    """同一数据集版本上建若干已完成任务，第 k 个任务第 i 个样本的分数为 score_fns[k](i)。"""
    ver, ep, _ = await _seed_n(n)
    async with SessionLocal() as s:
        sim = Grader(name=f"sim-{uuid.uuid4().hex}", type="similarity", version=1, config={})
        s.add(sim)
        await s.commit()
        gid = sim.id
    tids, sids = [], []
    for fn in score_fns:
        tid = await _create(ver, ep, gid)
        await _drain(jobs)
        async with SessionLocal() as s:
            rows = (await s.execute(select(EvalResult, Generation.sample_id).join(
                Generation, Generation.id == EvalResult.generation_id)
                .where(EvalResult.task_id == tid).order_by(Generation.sample_id))).all()
            sids = [sid for _, sid in rows]
            for i, (r, _) in enumerate(rows):
                r.score, r.passed, r.error = fn(i), True, ""
            (await s.get(EvalTask, tid)).status = "done"
            await s.commit()
        tids.append(tid)
    return tids, sids


async def test_compare_series_and_verdicts(client, jobs):  # noqa: F811
    (a, worse, same), sids = await _scored_tasks(
        jobs, 40, lambda i: 0.8, lambda i: 0.5 if i else 0.0, lambda i: 0.8 + (0.1 if i % 2 else -0.1))
    r = await client.get("/api/v1/compare", params={"task_ids": f"{a},{worse},{same},{worse}"}, headers=SERVICE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["anchor_task_id"] == a and body["paired_samples"] == 40
    assert [e["task_id"] for e in body["series"]] == [a, worse, same]  # 重复 id 去重、保持顺序
    by = {e["task_id"]: e for e in body["series"]}
    assert by[a]["vs_anchor"] is None
    assert by[worse]["vs_anchor"]["verdict"] == "worse" and by[worse]["vs_anchor"]["ci_high"] < 0
    assert by[same]["vs_anchor"]["verdict"] == "inconclusive"
    # 口径与唯一聚合入口一致
    async with SessionLocal() as s:
        scores = (await load_task_scores(s, await s.get(EvalTask, worse)))["per_sample"]
    assert by[worse]["mean"] == pytest.approx(sum(scores.values()) / 40, abs=1e-4)

    q = {"task_ids": f"{a},{worse},{same}"}
    top = (await client.get("/api/v1/compare/samples", params=q, headers=SERVICE)).json()
    first = top["items"][0]
    assert first["sample_id"] == sids[0] and first["delta_task_id"] == worse
    assert first["delta"] == pytest.approx(-0.8) and first["scores"][a] == pytest.approx(0.8)
    assert first["preview"].startswith("q")
    better = (await client.get("/api/v1/compare/samples", params={**q, "direction": "better"},
                               headers=SERVICE)).json()
    assert better["total"] == 20 and all(i["delta"] > 0 for i in better["items"])
    focused = (await client.get("/api/v1/compare/samples", params={**q, "focus": same, "limit": 5},
                                headers=SERVICE)).json()
    assert focused["total"] == 40 and len(focused["items"]) == 5
    assert {i["delta_task_id"] for i in focused["items"]} == {same}
    bad = await client.get("/api/v1/compare/samples", params={**q, "focus": a}, headers=SERVICE)
    assert bad.status_code == 422


async def test_compare_rejects_bad_input(client, jobs):  # noqa: F811
    t1, _ = await _done_task(jobs)
    t2, _ = await _done_task(jobs)
    for ids, code in ((t1, "NEED_TWO_TASKS"), (f"{t1},{t1}", "NEED_TWO_TASKS"),
                      (f"{t1},nope", "TASK_NOT_FOUND"), (f"{t1},{t2}", "VERSION_MISMATCH")):
        for path in ("/api/v1/compare", "/api/v1/compare/samples"):
            r = await client.get(path, params={"task_ids": ids}, headers=SERVICE)
            assert r.json()["detail"]["error"]["code"] == code, (path, ids)


async def test_compare_holdout_hides_preview(client, jobs):  # noqa: F811
    (a, b), _ = await _scored_tasks(jobs, 3, lambda i: 0.9, lambda i: 0.1)
    async with SessionLocal() as s:
        ver = await s.get(DatasetVersion, (await s.get(EvalTask, a)).dataset_version_id)
        (await s.get(Dataset, ver.dataset_id)).is_holdout = True
        await s.commit()
    body = (await client.get("/api/v1/compare/samples", params={"task_ids": f"{a},{b}"}, headers=SERVICE)).json()
    assert body["holdout"] is True and body["total"] == 3
    assert all(i["preview"] is None for i in body["items"])


async def _baseline(client, task_id: str) -> str:  # noqa: F811
    r = await client.post("/api/v1/baselines", json={"name": f"bl-{uuid.uuid4().hex}", "task_id": task_id},
                          headers=SERVICE)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_gate_history_persisted(client, jobs):  # noqa: F811
    (base, bad, good), sids = await _scored_tasks(
        jobs, 40, lambda i: 0.8, lambda i: 0.4 if i else 0.0, lambda i: 0.8)
    bid = await _baseline(client, base)
    alice = await _login(client, "alice")
    url = f"/api/v1/baselines/{bid}"
    r = (await client.post(f"{url}/check", json={"candidate_task_id": bad}, headers=SERVICE)).json()
    assert r["pass"] is False and r["verdict"] == "显著劣化"
    assert r["evidence_top_badcases"][0]["sample_id"] == sids[0]
    ok = (await client.post(f"{url}/check", json={"candidate_task_id": good}, headers=alice)).json()
    assert ok["pass"] is True and ok["triggered_by"] == "alice"

    hist = (await client.get(f"{url}/checks", headers=SERVICE)).json()
    assert hist["total"] == 2
    for saved, returned in zip(hist["items"], (ok, r)):  # SQLite 读回时间不带时区，不比较 created_at
        assert {**saved, "created_at": ""} == {**returned, "created_at": ""}
    assert r["triggered_by"] == "service" and r["baseline_task_id"] == base
    fails = (await client.get(f"{url}/checks", params={"result": "fail"}, headers=SERVICE)).json()
    assert [c["id"] for c in fails["items"]] == [r["id"]]

    # 没有结论的请求不落库
    assert (await client.post(f"{url}/check", json={"candidate_task_id": good, "tier": "smoke"},
                              headers=SERVICE)).status_code == 422
    assert (await client.get(f"{url}/checks", headers=SERVICE)).json()["total"] == 2
    assert (await client.get(url, headers=SERVICE)).json()["last_check"]["id"] == ok["id"]

    # 换基线后：历史保留检查当时的基线任务，但旧结论不再作为「最近一次检查」
    bob = await _login(client, "bob")
    await client.post(f"{url}:propose", json={"task_id": good}, headers=alice)
    swapped = (await client.post(f"{url}:approve", headers=bob)).json()
    assert swapped["task_id"] == good and swapped["last_check"] is None
    assert (await client.get(f"{url}/checks", headers=SERVICE)).json()["items"][0]["baseline_task_id"] == base


async def test_proposal_lifecycle_is_recorded(client, jobs):  # noqa: F811
    base, _ = await _done_task(jobs)
    cand, _ = await _done_task(jobs)
    bid = await _baseline(client, base)
    alice, bob = await _login(client, "alice"), await _login(client, "bob")
    url = f"/api/v1/baselines/{bid}"

    async def propose():
        return await client.post(f"{url}:propose", json={"task_id": cand, "reason": "r"}, headers=alice)

    first = (await propose()).json()["pending"]
    assert first["task"]["id"] == cand
    dup = await client.post(f"{url}:propose", json={"task_id": cand}, headers=bob)
    assert dup.json()["detail"]["error"]["code"] == "PENDING_EXISTS"  # 不能悄悄覆盖别人的提案
    assert (await client.post(f"{url}:reject", headers=SERVICE)).status_code == 403
    await client.post(f"{url}:reject", headers=alice)
    assert (await client.post(f"{url}:reject", headers=alice)).status_code == 409

    # bob 的页面还停在旧提案上：不能批准没看过的新提案
    second = (await propose()).json()["pending"]
    stale = await client.post(f"{url}:approve", json={"proposed_at": first["proposed_at"]}, headers=bob)
    assert stale.json()["detail"]["error"]["code"] == "PROPOSAL_CHANGED"
    await client.post(f"{url}:reject", json={"proposed_at": second["proposed_at"]}, headers=bob)
    third = (await propose()).json()["pending"]
    done = (await client.post(f"{url}:approve", json={"proposed_at": third["proposed_at"]}, headers=bob)).json()
    assert [(h["outcome"], h["reviewer"]) for h in done["history"]] == [
        ("withdrawn", "alice"), ("rejected", "bob"), ("approved", "bob")]
    assert all(h["from_task_id"] == base and h["decided_at"] for h in done["history"])


async def test_legacy_history_still_readable(client, jobs):  # noqa: F811
    from app.models import Baseline
    base, _ = await _done_task(jobs)
    bid = await _baseline(client, base)
    async with SessionLocal() as s:
        (await s.get(Baseline, bid)).approval = {"pending": None, "history": [{
            "task_id": base, "proposer": "alice", "reason": "", "proposed_at": "2026-12-01T00:00:00+00:00",
            "from_task_id": "gone", "reviewer": "bob", "approved_at": "2026-12-02T00:00:00+00:00"}]}
        await s.commit()
    h = (await client.get(f"/api/v1/baselines/{bid}", headers=SERVICE)).json()["history"][0]
    assert h["outcome"] == "approved" and h["decided_at"].startswith("2026-12-02") and h["from_task"] is None


async def test_duplicate_baseline_name(client, jobs):  # noqa: F811
    base, _ = await _done_task(jobs)
    body = {"name": f"dup-{uuid.uuid4().hex}", "task_id": base}
    assert (await client.post("/api/v1/baselines", json=body, headers=SERVICE)).status_code == 201
    r = await client.post("/api/v1/baselines", json=body, headers=SERVICE)
    assert r.status_code == 409 and r.json()["detail"]["error"]["code"] == "NAME_TAKEN"


async def test_task_list_filters(client, jobs):  # noqa: F811
    tid, ver = await _done_task(jobs)
    async with SessionLocal() as s:
        (await s.get(EvalTask, tid)).name = "100%_Match"
        await s.commit()

    async def ids(**params):
        r = await client.get("/api/v1/eval-tasks", params={"limit": 100, **params}, headers=SERVICE)
        assert r.status_code == 200, r.text
        return [t["id"] for t in r.json()["items"]]

    assert await ids(dataset_version_id=ver) == [tid]
    assert await ids(dataset_version_id=ver, tier="smoke") == []
    assert await ids(q="100%_match") == [tid]  # 通配符按字面匹配
    assert await ids(q=tid[:10]) == [tid]
