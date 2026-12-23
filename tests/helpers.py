from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from app.schemas import Movie
from app.service import MovieService

FetchCallable = Callable[[], Awaitable[list[Movie]]]


def make_movie(rank: int, title: str | None = None) -> Movie:
    return Movie(
        rank=rank,
        title=title or f"测试电影 {rank}",
        alternative_titles=[f"Alternative {rank}"],
        url=f"https://movie.douban.com/subject/{10000 + rank}/",
        cover_url=f"https://img.example.com/{rank}.jpg",
        rating=round(9.5 - rank * 0.1, 1),
        rating_count=1000 * rank,
        year=2026,
        info="2026-01-01(中国大陆) / 导演 / 演员 / 中国大陆 / 120分钟 / 剧情",
    )


def make_movies(count: int = 10, *, title_prefix: str = "测试电影") -> list[Movie]:
    return [make_movie(rank, title=f"{title_prefix} {rank}") for rank in range(1, count + 1)]


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeFetch:
    """可控制返回值/异常的异步抓取桩，记录调用次数。"""

    def __init__(self) -> None:
        self.calls = 0
        self.movies: list[Movie] = make_movies()
        self.error: Exception | None = None

    async def __call__(self) -> list[Movie]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return list(self.movies)


def fixed_utcnow() -> datetime:
    return datetime(2026, 12, 23, 8, 0, tzinfo=UTC)


def build_service(
    fetch: FetchCallable,
    *,
    ttl_seconds: float = 600,
    serve_stale_on_error: bool = True,
    clock: FakeClock | None = None,
    utcnow: Callable[[], datetime] = fixed_utcnow,
) -> MovieService:
    return MovieService(
        fetch,
        ttl_seconds=ttl_seconds,
        serve_stale_on_error=serve_stale_on_error,
        clock=clock or FakeClock(),
        utcnow=utcnow,
    )
