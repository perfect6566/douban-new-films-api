from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置，可通过环境变量（前缀 DOUBAN_TOP10_）或 .env 文件覆盖dddddddddddddsadasdadasdasdasda。"""

    model_config = SettingsConfigDict(
        env_prefix="DOUBAN_TOP10_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Douban Top 10 API"
    api_prefix: str = "/api/v1"
    debug: bool = False
    cors_origins: list[str] = Field(default_factory=list)

    # 抓取结果的内存缓存时间（秒）；0 表示每次都重新抓取
    cache_ttl_seconds: int = Field(default=600, ge=0, le=86400)
    # 访问豆瓣的超时时间（秒）
    request_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # 访问豆瓣失败后的重试次数（不含首次请求）
    http_retries: int = Field(default=1, ge=0, le=5)
    # 重试退避基数（秒），第 n 次重试等待 n * 该值
    retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    # 上游抓取失败时，是否返回已过期的旧缓存作为兜底
    serve_stale_on_error: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
