from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.errors import UpstreamError
from app.schemas import Movie
from tests.helpers import FakeClock, FakeFetch, build_service, make_movie, make_movies


def _advancing_utcnow():
    current = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)

    def now() -> datetime:
        return current

    def advance(seconds: float) -> None:
        nonlocal current
        current = current + timedelta(seconds=seconds)

    return now, advance


def test_first_call_fetches_and_slices_limit() -> None:
    fetch = FakeFetch()
    service = build_service(fetch)

    result = asyncio.run(service.get_top(limit=3))

    assert fetch.calls == 1
    assert result.count == 3
    assert [movie.rank for movie in result.items] == [1, 2, 3]
    assert result.list_name == "豆瓣新片榜"
    assert result.source_url == "https://movie.douban.com/chart"
    assert result.stale is False
    assert result.fetched_at == datetime(2026, 12, 23, 8, 0, tzinfo=UTC)


def test_cache_hit_within_ttl_returns_full_list_without_refetching() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    service = build_service(fetch, ttl_seconds=600, clock=clock)

    first = asyncio.run(service.get_top(limit=2))
    clock.advance(599)
    second = asyncio.run(service.get_top(limit=10))

    assert fetch.calls == 1
    assert first.count == 2
    assert second.count == 10
    assert second.fetched_at == first.fetched_at
    assert second.stale is False
    assert [movie.rank for movie in second.items] == list(range(1, 11))


def test_cache_expires_after_ttl_and_refetches() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    now, advance_now = _advancing_utcnow()
    service = build_service(fetch, ttl_seconds=600, clock=clock, utcnow=now)

    first = asyncio.run(service.get_top())
    clock.advance(600)
    advance_now(600)
    fetch.movies = make_movies(title_prefix="新片")
    second = asyncio.run(service.get_top(limit=3))

    assert fetch.calls == 2
    assert second.items[0].title == "新片 1"
    assert second.fetched_at == datetime(2026, 12, 23, 8, 10, tzinfo=UTC)
    assert second.fetched_at != first.fetched_at


def test_refresh_bypasses_fresh_cache() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    service = build_service(fetch, ttl_seconds=600, clock=clock)

    asyncio.run(service.get_top(limit=10))
    fetch.movies = make_movies(title_prefix="刷新后")
    refreshed = asyncio.run(service.get_top(limit=2, refresh=True))

    assert fetch.calls == 2
    assert refreshed.count == 2
    assert refreshed.items[0].title == "刷新后 1"


def test_zero_ttl_disables_cache() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    service = build_service(fetch, ttl_seconds=0, clock=clock)

    asyncio.run(service.get_top())
    asyncio.run(service.get_top())

    assert fetch.calls == 2


def test_upstream_error_without_cache_propagates() -> None:
    fetch = FakeFetch()
    fetch.error = UpstreamError("Douban returned HTTP 403")
    service = build_service(fetch)

    with pytest.raises(UpstreamError, match="HTTP 403"):
        asyncio.run(service.get_top())


def test_upstream_error_serves_stale_cache_then_recovers() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    service = build_service(fetch, ttl_seconds=60, clock=clock)

    original = asyncio.run(service.get_top(limit=10))
    clock.advance(120)
    fetch.error = UpstreamError("Douban returned HTTP 503")
    stale = asyncio.run(service.get_top(limit=5))

    assert fetch.calls == 2
    assert stale.stale is True
    assert stale.count == 5
    assert stale.fetched_at == original.fetched_at
    assert [movie.title for movie in stale.items] == [movie.title for movie in original.items[:5]]

    clock.advance(1)
    fetch.error = None
    recovered = asyncio.run(service.get_top(limit=10))

    assert fetch.calls == 3
    assert recovered.stale is False


def test_stale_fallback_can_be_disabled() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    service = build_service(fetch, ttl_seconds=60, serve_stale_on_error=False, clock=clock)

    asyncio.run(service.get_top())
    clock.advance(120)
    fetch.error = UpstreamError("Douban returned HTTP 503")

    with pytest.raises(UpstreamError, match="HTTP 503"):
        asyncio.run(service.get_top())
    assert fetch.calls == 2


def test_empty_upstream_result_is_treated_as_error() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    service = build_service(fetch, ttl_seconds=60, clock=clock)

    asyncio.run(service.get_top())
    clock.advance(120)
    fetch.movies = []

    stale = asyncio.run(service.get_top())

    assert fetch.calls == 2
    assert stale.stale is True
    assert stale.count == 10


def test_limit_is_capped_at_ten_items() -> None:
    clock = FakeClock()
    fetch = FakeFetch()
    fetch.movies = make_movies(10) + [
        make_movie(1, title="额外电影 1"),
        make_movie(2, title="额外电影 2"),
    ]
    service = build_service(fetch, ttl_seconds=60, clock=clock)

    result = asyncio.run(service.get_top())

    assert result.count == 10
    assert [movie.rank for movie in result.items] == list(range(1, 11))
    assert [movie.title for movie in result.items] == [f"测试电影 {rank}" for rank in range(1, 11)]


@pytest.mark.parametrize("limit", [0, 11, -1])
def test_invalid_limit_is_rejected(limit: int) -> None:
    service = build_service(FakeFetch())

    with pytest.raises(ValueError, match="limit must be between 1 and 10"):
        asyncio.run(service.get_top(limit=limit))


def test_concurrent_requests_share_a_single_fetch() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def fetch() -> list[Movie]:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return make_movies()

    service = build_service(fetch)

    async def scenario() -> tuple:
        first = asyncio.create_task(service.get_top())
        await started.wait()
        second = asyncio.create_task(service.get_top(limit=3))
        await asyncio.sleep(0)
        release.set()
        return await asyncio.gather(first, second)

    first_result, second_result = asyncio.run(scenario())

    assert calls == 1
    assert first_result.count == 10
    assert second_result.count == 3
    assert first_result.stale is False
    assert second_result.stale is False


def test_concurrent_refresh_requests_collapse_into_one_fetch() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def fetch() -> list[Movie]:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return make_movies()

    service = build_service(fetch)

    async def scenario() -> tuple:
        first = asyncio.create_task(service.get_top(refresh=True))
        await started.wait()
        second = asyncio.create_task(service.get_top(refresh=True))
        await asyncio.sleep(0)
        release.set()
        return await asyncio.gather(first, second)

    first_result, second_result = asyncio.run(scenario())

    assert calls == 1
    assert first_result.count == 10
    assert second_result.count == 10
