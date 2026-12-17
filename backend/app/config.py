"""应用配置：全部经环境变量注入，见 .env.example。"""
from functools import lru_cache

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
