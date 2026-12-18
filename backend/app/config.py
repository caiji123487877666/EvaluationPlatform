"""应用配置：全部经环境变量注入，见 .env.example。"""
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://eval:eval@localhost:5432/evalplatform"
    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint: str = "localhost:9000"
    s3_access_key: str = "eval"
    s3_secret_key: str = "evaldev123"
    s3_bucket: str = "eval-platform"
    s3_secure: bool = False

    env: str = "dev"  # dev|prod：prod 下启动时强制校验密钥配置
    master_key: str = ""
    api_token: str = "dev-token"
    # 控制台登录：JWT 签名密钥与有效期。prod 必须配置独立随机值
    jwt_secret: str = "dev-jwt-secret-change-me-before-production"
    jwt_ttl_hours: int = 12
    # 前端构建产物目录；存在时由 API 进程直接提供页面（单服务部署）
    frontend_dist: str = "frontend_dist"

    # 门禁通知：群机器人 Webhook。kind 取 feishu / dingtalk / wecom / generic（通用 JSON）
    notify_webhook_url: str = ""
    notify_webhook_kind: Literal["feishu", "dingtalk", "wecom", "generic"] = "generic"
    notify_on_pass: bool = False  # 默认只通知未通过和未执行
    notify_task_events: bool = True  # 任务失败、暂停时通知
    # 控制台对外地址，用于通知里的链接，如 https://eval.example.com；为空时消息不带链接
    console_base_url: str = ""

    default_concurrency: int = 10
    default_n_runs: int = 1
    smoke_sample_size: int = 150
    cost_overrun_ratio: float = 1.2

    # 出站限流默认值（端点级可覆盖）
    default_rpm: int = 60
    llm_timeout_s: float = 120.0
    llm_max_retries: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()


def validate_startup() -> None:
    """生产环境启动校验：弱密钥配置直接拒绝启动，而不是等到首次调用才失败。"""
    s = get_settings()
    if s.env == "prod":
        if not s.master_key:
            raise RuntimeError("prod 环境必须配置 MASTER_KEY（Fernet 主密钥）")
        if s.api_token in ("", "dev-token"):
            raise RuntimeError("prod 环境必须配置强 API_TOKEN（不得使用默认 dev-token）")
        if s.jwt_secret.startswith("dev-") or len(s.jwt_secret) < 32:
            raise RuntimeError("prod 环境必须配置至少 32 位的随机 JWT_SECRET")
