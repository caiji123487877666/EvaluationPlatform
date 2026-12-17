"""集成测试 conftest：sqlite+aiosqlite + fakeredis + mock LLM/MinIO。

通过环境变量让 db.py 用 sqlite，worker/storage/llm 用 monkeypatch 替换掉。
"""
import os

import pytest
import pytest_asyncio

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("API_TOKEN", "test-token")
# 必须是合法的 Fernet 密钥，否则一旦测试涉及端点密钥加解密就会失败
os.environ.setdefault("MASTER_KEY", "dGVzdC1tYXN0ZXIta2V5LWZvci11bml0LXRlc3RzISE=")

# 模块导入顺序：先设 env 再 import app
from app.db import Base, SessionLocal, engine  # noqa: E402


# 入队记录：测试可以断言 Worker / 任务服务入队了哪些作业
enqueued: list[tuple] = []


class _FakeQueue:
    async def enqueue_job(self, *a, **kw):
        enqueued.append(a)
        return None

    async def close(self):
        pass


async def _fake_queue():
    return _FakeQueue()


@pytest.fixture
def jobs():
    return enqueued


@pytest_asyncio.fixture(autouse=True)
async def fake_redis(monkeypatch):
    """把 queue.raw_redis 替换成 fakeredis 实例（幂等键/限流/分片计数都走这里）。"""
    from app import queue

    from fakeredis.aioredis import FakeRedis
    fr = FakeRedis(decode_responses=True)

    monkeypatch.setattr(queue, "raw_redis", lambda: fr)

    monkeypatch.setattr(queue, "get_queue", _fake_queue)
    enqueued.clear()
    yield fr
    await fr.aclose()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def db_session():
    async with SessionLocal() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def fake_storage(monkeypatch):
    """mock MinIO 所有调用，worker/storage 不碰真实存储。"""
    from app import storage

    async def _put_text(key, text, content_type="text/plain"):
        return f"s3://fake/{key}"

    async def _get_text(key):
        return ""

    async def _put_json(key, payload):
        return f"s3://fake/{key}"

    monkeypatch.setattr(storage, "put_text", _put_text)
    monkeypatch.setattr(storage, "get_text", _get_text)
    monkeypatch.setattr(storage, "put_json", _put_json)


@pytest_asyncio.fixture(autouse=True)
async def fake_llm(monkeypatch):
    """mock LLM 客户端：返回固定输出，不走真实网络。"""
    from app import worker as w

    class _Result:
        content = "42"; tokens_used = 5; latency_ms = 0.0
        system_fingerprint = ""; served_model_version = ""

    class _Client:
        async def chat(self, messages, params=None):
            return _Result()

    monkeypatch.setattr(w, "_llm_client_from_snapshot", lambda *a, **kw: _Client())
