"""开发引导：确保 MinIO bucket 存在并建表。

生产环境建表应走 `alembic upgrade head`；此处的 create_all 仅用于
本地快速启动与 compose 一键起服务，与迁移向前兼容。
"""
import asyncio

from minio import Minio

from app.config import get_settings
from app.db import Base, engine
from app import models  # noqa: F401


def ensure_bucket() -> None:
    s = get_settings()
    client = Minio(s.s3_endpoint, access_key=s.s3_access_key,
                   secret_key=s.s3_secret_key, secure=s.s3_secure)
    if not client.bucket_exists(s.s3_bucket):
        client.make_bucket(s.s3_bucket)


async def create_tables() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def main() -> None:
    ensure_bucket()
    asyncio.run(create_tables())


if __name__ == "__main__":
    main()
