"""OpenAI 兼容模型端点客户端：指数退避重试 + Redis 全局限流。

- 限流用 Redis 固定窗口（INCR + EXPIRE），跨 worker 副本/进程全局生效；
- 仅 429/5xx 与网络错误重试，4xx（密钥错误、参数错误）直接失败；
- 限流队列挤不过来时抛 RateLimited（与真正推理失败区分），Worker 收到会标"临时资源不足"而非计入推理失败；
- 响应记录 system_fingerprint 与实际服务模型版本，用于追踪服务商静默更新；
- 出站脱敏由 mask 开关控制（默认关，按数据集配置启用，见 security.py 说明）。
"""
import asyncio
import time
from dataclasses import dataclass, field

import httpx

from app.config import get_settings
from app import queue
from app.security import mask_payload


class RateLimited(Exception):
    """端点限流队列等待超时，属于基础设施问题，不计入模型失败率。"""


async def _acquire_rate_slot(endpoint_id: str, rpm: int, max_wait_s: float = 300.0) -> None:
    """Redis 固定窗口限流：rl:{endpoint}:{minute} 计数，超限则睡到下一窗口。

    挤不过来时抛 RateLimited（不是 RuntimeError），worker 可区分处理。
    """
    limit = max(rpm, 1)
    deadline = time.monotonic() + max_wait_s
    redis = queue.raw_redis()
    while True:
        window = int(time.time() // 60)
        key = f"rl:{endpoint_id}:{window}"
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, 120)
        if count <= limit:
            return
        if time.monotonic() > deadline:
            raise RateLimited(f"端点 {endpoint_id} 限流等待超时（rpm={limit}，等待 {max_wait_s}s）")
        await asyncio.sleep(min(2.0, 60 - time.time() % 60 + 0.05))


@dataclass
class ChatResult:
    content: str
    tokens_used: int
    latency_ms: float
    system_fingerprint: str = ""
    served_model_version: str = ""
    extra: dict = field(default_factory=dict)


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str,
                 endpoint_id: str, rpm: int | None = None, mask: bool = False):
        s = get_settings()
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.endpoint_id = endpoint_id
        self.rpm = rpm or s.default_rpm
        self.mask = mask
        self.timeout = s.llm_timeout_s
        self.max_retries = s.llm_max_retries

    async def chat(self, messages: list[dict], params: dict | None = None) -> ChatResult:
        payload = {
            "model": self.model,
            "messages": mask_payload(messages) if self.mask else messages,
            **(params or {}),
        }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        backoff = 1.0
        last_err: Exception | None = None

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for _ in range(self.max_retries):
                try:
                    await _acquire_rate_slot(self.endpoint_id, self.rpm)
                except RateLimited:
                    raise  # 限流失败原样抛出，让调用方区分处理
                started = time.monotonic()
                try:
                    resp = await client.post(f"{self.base_url}/chat/completions",
                                             json=payload, headers=headers)
                    if resp.status_code >= 400 and resp.status_code not in (429, 500, 502, 503, 504):
                        # 4xx 是确定性错误（密钥/参数），重试无意义，直接失败
                        raise RuntimeError(
                            f"模型端点返回 {resp.status_code}: {resp.text[:200]}")
                    resp.raise_for_status()
                    data = resp.json()
                    choice = data["choices"][0]["message"]["content"]
                    usage = data.get("usage") or {}
                    return ChatResult(
                        content=choice,
                        tokens_used=int(usage.get("total_tokens") or 0),
                        latency_ms=(time.monotonic() - started) * 1000,
                        system_fingerprint=data.get("system_fingerprint") or "",
                        served_model_version=data.get("model") or "",
                    )
                except RuntimeError:
                    raise  # 4xx 确定性错误不重试
                except (httpx.HTTPStatusError, httpx.TransportError) as e:
                    last_err = e
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 30)
        raise RuntimeError(f"模型端点调用失败（重试 {self.max_retries} 次）: {last_err}")
