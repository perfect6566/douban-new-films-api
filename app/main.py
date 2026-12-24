from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__, releases
from app.config import Settings, get_settings
from app.errors import register_exception_handlers
from app.releases import DoubanTop100Scraper, Top100Service
from app.routers import health, movies
from app.scraper import DoubanScraper, create_http_client
from app.service import MovieService

logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {"name": "movies", "description": "豆瓣新片榜电影评分排行"},
    {"name": "health", "description": "服务健康检查"},
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    http_client = None

    if app.state.movie_service is None or app.state.top100_service is None:
        http_client = create_http_client(timeout=settings.request_timeout_seconds)
        app.state.http_client = http_client

    if app.state.movie_service is None:
        assert http_client is not None
        scraper = DoubanScraper(
            http_client,
            retries=settings.http_retries,
            retry_backoff_seconds=settings.retry_backoff_seconds,
        )
        app.state.movie_service = MovieService(
            scraper.fetch_new_films,
            ttl_seconds=settings.cache_ttl_seconds,
            serve_stale_on_error=settings.serve_stale_on_error,
        )

    if app.state.top100_service is None:
        assert http_client is not None
        top100_scraper = DoubanTop100Scraper(
            http_client,
            retries=settings.http_retries,
            retry_backoff_seconds=settings.retry_backoff_seconds,
        )
        app.state.top100_service = Top100Service(
            top100_scraper.fetch_top100,
            ttl_seconds=settings.cache_ttl_seconds,
            serve_stale_on_error=settings.serve_stale_on_error,
        )

    logger.info("%s %s started", app.title, app.version)
    try:
        yield
    finally:
        if http_client is not None:
            await http_client.aclose()
        logger.info("%s %s stopped", app.title, app.version)


def create_app(
    settings: Settings | None = None,
    service: MovieService | None = None,
    top100_service: Top100Service | None = None,
) -> FastAPI:
    """创建 FastAPI 应用；测试时可注入独立的配置与服务实例。"""
    settings = settings or get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "抓取豆瓣电影排行榜「新片榜」前 10 名评分与新片 Top 100 评分榜，"
            "内置内存缓存、并发合并与旧缓存兜底。"
        ),
        lifespan=lifespan,
        debug=settings.debug,
        openapi_tags=OPENAPI_TAGS,
    )
    app.state.settings = settings
    app.state.movie_service = service
    app.state.top100_service = top100_service
    app.state.http_client = None

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials="*" not in settings.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(releases.router)
    app.include_router(movies.router, prefix=settings.api_prefix)
    return app


app = create_app()
