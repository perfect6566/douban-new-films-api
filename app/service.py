from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from app.constants import SOURCE_LIST_NAME, SOURCE_URL, TOP_LIMIT
from app.errors import UpstreamError
from app.schemas import Movie, TopMoviesResponse

logger = logging.getLogger(__name__)

MovieFetcher = Callable[[], Awaitable[list[Movie]]]
MonotonicClock = Callable[[], float]
UtcNow = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MovieService:
    """豆瓣新片榜查询服务：内存 TTL 缓存 + 并发合并 + 失败时可选旧缓存兜底。"""

    def __init__(
        self,
        fetch_movies: MovieFetcher,
        *,
        ttl_seconds: float = 600,
        serve_stale_on_error: bool = True,
        source_url: str = SOURCE_URL,
        list_name: str = SOURCE_LIST_NAME,
        clock: MonotonicClock = time.monotonic,
        utcnow: UtcNow = _utc_now,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be >= 0")
        self._fetch_movies = fetch_movies
        self._ttl_seconds = ttl_seconds
        self._serve_stale_on_error = serve_stale_on_error
        self._source_url = source_url
        self._list_name = list_name
        self._clock = clock
        self._utcnow = utcnow

        self._items: tuple[Movie, ...] | None = None
        self._fetched_at: datetime | None = None
        self._expires_at: float | None = None
        self._generation = 0
        self._lock = asyncio.Lock()

    def _cache_is_fresh(self) -> bool:
        return (
            self._items is not None
            and self._expires_at is not None
            and self._clock() < self._expires_at
        )

    def _build_response(
        self,
        items: tuple[Movie, ...],
        fetched_at: datetime,
        *,
        limit: int,
        stale: bool,
    ) -> TopMoviesResponse:
        selected = list(items[:limit])
        return TopMoviesResponse(
            list_name=self._list_name,
            source_url=self._source_url,
            fetched_at=fetched_at,
            count=len(selected),
            stale=stale,
            items=selected,
        )

    def _cached_response(self, limit: int, *, stale: bool = False) -> TopMoviesResponse:
        assert self._items is not None
        assert self._fetched_at is not None
        return self._build_response(self._items, self._fetched_at, limit=limit, stale=stale)

    async def get_top(self, limit: int = TOP_LIMIT, *, refresh: bool = False) -> TopMoviesResponse:
        """返回豆瓣新片榜前 limit 名。

        - 缓存未过期且未指定 refresh 时直接返回缓存；
        - 多个并发请求只会触发一次上游抓取；
        - 抓取失败时，若存在旧缓存且允许兜底，则返回 stale=True 的旧数据。
        """
        if not 1 <= limit <= TOP_LIMIT:
            raise ValueError(f"limit must be between 1 and {TOP_LIMIT}")

        if not refresh and self._cache_is_fresh():
            return self._cached_response(limit)

        observed_generation = self._generation
        async with self._lock:
            # 等锁期间可能已有其他请求完成了刷新，直接复用最新缓存
            if self._cache_is_fresh() and (not refresh or self._generation != observed_generation):
                return self._cached_response(limit)

            try:
                fetched = await self._fetch_movies()
                movies = tuple(fetched)[:TOP_LIMIT]
                if not movies:
                    raise UpstreamError("Movie source returned an empty list")
            except UpstreamError as exc:
                if (
                    self._serve_stale_on_error
                    and self._items is not None
                    and self._fetched_at is not None
                ):
                    logger.warning(
                        "Serving stale cached movie list after upstream failure: %s",
                        exc.message,
                    )
                    return self._cached_response(limit, stale=True)
                raise

            now = self._utcnow()
            self._items = movies
            self._fetched_at = now
            self._expires_at = self._clock() + self._ttl_seconds
            self._generation += 1
            return self._build_response(movies, now, limit=limit, stale=False)
