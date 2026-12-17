"""样本选择与生成分片计划：Worker 与任务服务（resume）共用，避免两边各抄一份逻辑。

- 样本按主键排序后再做冒烟抽样：PG 不保证无序查询的返回顺序，没有 order_by 时
  即使随机种子固定，基线与候选也可能抽到不同子集；
- 分片边界、总调用数、Redis 上的分片状态都由这里统一计算与重置。
"""
import random

from sqlalchemy import select

from app.config import get_settings

SHARD_SIZE = 150  # 每个生成分片的样本数
SMOKE_SEED = 42


def apply_tier(items: list, tier: str) -> list:
    """对已按主键排序的序列做确定性冒烟抽样，结果仍按原顺序排列。

    rng.sample 只依赖序列长度与种子，因此对样本对象和对样本 id 抽样选中的位置完全一致。
    """
    smoke_size = get_settings().smoke_sample_size
    if tier != "smoke" or len(items) <= smoke_size:
        return list(items)
    picked = sorted(random.Random(SMOKE_SEED).sample(range(len(items)), smoke_size))
    return [items[i] for i in picked]


def shard_count(n_samples: int) -> int:
    return max(1, (n_samples + SHARD_SIZE - 1) // SHARD_SIZE)


async def load_samples(session, snap: dict) -> list:
    from app.models import Sample

    samples = (await session.execute(
        select(Sample).where(Sample.version_id == snap["dataset_version_id"])
        .order_by(Sample.id))).scalars().all()
    return apply_tier(list(samples), snap["tier"])


async def count_planned_samples(session, snap: dict) -> int:
    """只查 id 计数，不把整版样本加载进 API 进程。"""
    from app.models import Sample

    ids = (await session.execute(
        select(Sample.id).where(Sample.version_id == snap["dataset_version_id"])
        .order_by(Sample.id))).scalars().all()
    return len(apply_tier(list(ids), snap["tier"]))


async def prepare_generation_round(redis, task_id: str, n_samples: int, n_runs: int,
                                   *, reset_tokens: bool) -> int:
    """开始（或重新开始）一轮生成：写入分片计划并清掉上一轮遗留的状态。

    上一轮的 shard_done 标记必须清掉，否则重新入队后第一个跑完的分片会误以为
    所有分片都完成了，提前触发评分。token 计数只在全新任务时清零；resume 保留累计值。
    """
    n_shards = shard_count(n_samples)
    ttl = 86400
    async for key in redis.scan_iter(match=f"task:{task_id}:shard_done:*"):
        await redis.delete(key)
    for suffix in ("paused", "finalizing", "score_enqueued"):
        await redis.delete(f"task:{task_id}:{suffix}")
    await redis.set(f"task:{task_id}:gen_total", n_samples * n_runs, ex=ttl)
    await redis.set(f"task:{task_id}:shards_total", n_shards, ex=ttl)
    if reset_tokens:
        await redis.set(f"task:{task_id}:tokens", 0, ex=ttl)
    return n_shards
