"""arq 队列连接（Redis 同时承担 broker / 幂等键 / 进度缓存 / 限流窗口）。

连接为进程级单例复用，避免每次调用新建连接造成泄漏。
"""
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from redis.asyncio import Redis

from app.config import get_settings

_redis: Redis | None = None
_queue: ArqRedis | None = None


def arq_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


async def get_queue() -> ArqRedis:
    global _queue
    if _queue is None:
        _queue = await create_pool(arq_settings())
    return _queue


def raw_redis() -> Redis:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis
