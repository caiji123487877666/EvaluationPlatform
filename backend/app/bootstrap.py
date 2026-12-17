"""开发引导：确保 MinIO bucket 存在。

建表统一走 `alembic upgrade head`（compose 启动命令里已包含）。
不要再用 create_all 建表：create_all 建出的库没有 alembic_version 记录，
之后执行 alembic upgrade 会因表已存在而失败。

本地临时起一个一次性库（例如手工调试）时可以加 --create-all，正式环境禁止使用。
"""
import asyncio
import sys

from minio import Minio

from app.config import get_settings


def ensure_bucket() -> None:
    s = get_settings()
    client = Minio(s.s3_endpoint, access_key=s.s3_access_key,
                   secret_key=s.s3_secret_key, secure=s.s3_secure)
    if not client.bucket_exists(s.s3_bucket):
        client.make_bucket(s.s3_bucket)


async def _create_all_for_throwaway_db() -> None:
    from app import models  # noqa: F401  确保模型注册到 metadata
    from app.db import Base, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def main() -> None:
    ensure_bucket()
    if "--create-all" in sys.argv:
        print("警告：--create-all 仅用于一次性调试库，该库之后不能再执行 alembic upgrade")
        asyncio.run(_create_all_for_throwaway_db())


if __name__ == "__main__":
    main()
