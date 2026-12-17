"""控制台接口：登录、两人审批、报告、进度、按样本下钻、hold-out 隐藏。"""
import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.main import app
from app.models import Dataset, DatasetVersion, User
from app.security import hash_password
from test_integration import _create, _drain, _seed_n

SERVICE = {"Authorization": "Bearer test-token"}


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as c:
        yield c


async def _user(name: str, password: str = "secret-pass") -> None:
    async with SessionLocal() as s:
        if (await s.execute(select(User).where(User.username == name))).scalar_one_or_none() is None:
            s.add(User(username=name, display_name=name.title(), password_hash=hash_password(password)))
            await s.commit()


async def _login(client, name: str) -> dict:
    await _user(name)
    r = await client.post("/api/v1/auth/login", json={"username": name, "password": "secret-pass"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _done_task(jobs, n=3, n_runs=1):
    ver, ep, g = await _seed_n(n)
    tid = await _create(ver, ep, g, n_runs=n_runs)
    await _drain(jobs)
    return tid, ver


async def test_login_and_me(client):
    await _user("alice")
    bad = await client.post("/api/v1/auth/login", json={"username": "alice", "password": "nope-nope"})
    assert bad.status_code == 401
    missing = await client.post("/api/v1/auth/login", json={"username": "ghost", "password": "nope-nope"})
    assert missing.json() == bad.json()  # 不暴露账号是否存在
    h = await _login(client, "alice")
    me = await client.get("/api/v1/auth/me", headers=h)
    assert me.json()["username"] == "alice" and me.json()["kind"] == "user"
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer junk"})).status_code == 401


async def test_baseline_dual_control(client, jobs):
    base, _ = await _done_task(jobs)
    cand, _ = await _done_task(jobs)
    alice, bob = await _login(client, "alice"), await _login(client, "bob")
    r = await client.post("/api/v1/baselines", json={"name": "bl-dual", "task_id": base}, headers=alice)
    bid = r.json()["id"]
    assert (await client.post(f"/api/v1/baselines/{bid}:propose", json={"task_id": cand},
                              headers=SERVICE)).status_code == 403  # 服务 token 不能参与审批
    r = await client.post(f"/api/v1/baselines/{bid}:propose", json={"task_id": cand, "reason": "新版本"},
                          headers=alice)
    assert r.json()["pending"]["proposer"] == "alice"
    assert (await client.post(f"/api/v1/baselines/{bid}:approve", headers=alice)).status_code == 403
    r = await client.post(f"/api/v1/baselines/{bid}:approve", headers=bob)
    body = r.json()
    assert body["task_id"] == cand and body["pending"] is None
    assert body["history"][-1]["reviewer"] == "bob" and body["history"][-1]["from_task_id"] == base
    listed = (await client.get("/api/v1/baselines", headers=bob)).json()["items"]
    assert any(b["id"] == bid for b in listed)


async def test_report_progress_and_list(client, jobs):
    tid, _ = await _done_task(jobs, n=4, n_runs=2)
    rep = (await client.get(f"/api/v1/eval-tasks/{tid}/report", headers=SERVICE)).json()
    assert rep["metrics"]["overall"]["n"] == 4
    assert sum(b["count"] for b in rep["histogram"]) == 4
    assert rep["snapshot"]["n_runs"] == 2 and rep["graders"][0]["type"] == "rule"
    prog = (await client.get(f"/api/v1/eval-tasks/{tid}/progress", headers=SERVICE)).json()
    assert prog["generation"] == {"done": 8, "total": 8} and prog["scoring"] == {"done": 8, "total": 8}
    items = (await client.get("/api/v1/eval-tasks", params={"status": "done"}, headers=SERVICE)).json()["items"]
    mine = next(i for i in items if i["id"] == tid)
    assert mine["overall"]["mean"] == 1.0 and mine["model"] == "m"
    assert all(i["status"] == "done" for i in items)


async def test_samples_drilldown(client, jobs):
    tid, _ = await _done_task(jobs, n=3, n_runs=2)
    page = (await client.get(f"/api/v1/eval-tasks/{tid}/samples", params={"limit": 2},
                             headers=SERVICE)).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    first = page["items"][0]
    assert first["score"] == 1.0 and first["runs"] == 2 and first["preview"].startswith("q")
    assert page["flag_counts"]["veto"] == 0
    none = (await client.get(f"/api/v1/eval-tasks/{tid}/samples", params={"flag": "veto"},
                             headers=SERVICE)).json()
    assert none["total"] == 0
    detail = (await client.get(f"/api/v1/eval-tasks/{tid}/samples/{first['sample_id']}",
                               headers=SERVICE)).json()
    assert detail["input"]["question"].startswith("q") and len(detail["runs"]) == 2
    assert detail["runs"][0]["results"][0]["passed"] is True
    assert (await client.get(f"/api/v1/eval-tasks/{tid}/samples/nope", headers=SERVICE)).status_code == 404


async def test_holdout_hides_content(client, jobs):
    tid, ver = await _done_task(jobs, n=2)
    async with SessionLocal() as s:
        ds = await s.get(Dataset, (await s.get(DatasetVersion, ver)).dataset_id)
        ds.is_holdout = True
        await s.commit()
    page = (await client.get(f"/api/v1/eval-tasks/{tid}/samples", headers=SERVICE)).json()
    assert page["holdout"] is True and page["items"][0]["preview"] is None
    detail = (await client.get(f"/api/v1/eval-tasks/{tid}/samples/{page['items'][0]['sample_id']}",
                               headers=SERVICE)).json()
    assert detail["input"] is None and detail["reference"] is None
    assert all(r["output"] is None for r in detail["runs"])
    assert detail["score"] == 1.0  # 分数照常给


async def test_report_flag_counts_match_samples_filter(client, jobs):
    """数据质量条的数字 = 点进去按标记筛出的样本数（报告按样本计数，不按轮次）。"""
    tid, _ = await _done_task(jobs, n=3, n_runs=2)
    rep = (await client.get(f"/api/v1/eval-tasks/{tid}/report", headers=SERVICE)).json()
    for flag, count in rep["flag_counts"].items():
        page = (await client.get(f"/api/v1/eval-tasks/{tid}/samples", params={"flag": flag},
                                 headers=SERVICE)).json()
        assert page["total"] == count, flag
