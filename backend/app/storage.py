"""MinIO 对象存储封装：数据集快照、原始输出、报告产物。

minio SDK 是同步客户端，这里统一用 asyncio.to_thread 包装，
避免在事件循环里做阻塞 IO（否则实际并发远低于配置值）。
"""
import asyncio
import io
import json

from minio import Minio

from app.config import get_settings

_client: Minio | None = None


def _get_client() -> Minio:
    global _client
    if _client is None:
        s = get_settings()
        _client = Minio(s.s3_endpoint, access_key=s.s3_access_key,
                        secret_key=s.s3_secret_key, secure=s.s3_secure)
    return _client


async def put_json(key: str, payload) -> str:
    data = json.dumps(payload, ensure_ascii=False).encode()
    s = get_settings()
    await asyncio.to_thread(_get_client().put_object, s.s3_bucket, key,
                            io.BytesIO(data), len(data), content_type="application/json")
    return f"s3://{s.s3_bucket}/{key}"


def _read_all(resp) -> bytes:
    try:
        return resp.read()
    finally:
        resp.close()
        resp.release_conn()


async def get_json(key: str):
    s = get_settings()
    resp = await asyncio.to_thread(_get_client().get_object, s.s3_bucket, key)
    return json.loads((await asyncio.to_thread(_read_all, resp)).decode())


async def put_text(key: str, text: str, content_type: str = "text/plain") -> str:
    data = text.encode()
    s = get_settings()
    await asyncio.to_thread(_get_client().put_object, s.s3_bucket, key,
                            io.BytesIO(data), len(data), content_type=content_type)
    return f"s3://{s.s3_bucket}/{key}"


async def get_text(key: str) -> str:
    s = get_settings()
    resp = await asyncio.to_thread(_get_client().get_object, s.s3_bucket, key)
    return (await asyncio.to_thread(_read_all, resp)).decode()


def key_from_uri(uri: str) -> str:
    """s3://bucket/key -> key"""
    return uri.split("/", 3)[3]
