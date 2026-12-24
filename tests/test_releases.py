from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import UpstreamError
from app.main import create_app
from app.releases import (
    DoubanTop100Scraper,
    Top100Service,
    default_year_range,
    normalize_year_range,
    parse_new_search_items,
)
from app.schemas import NewFilmItem
from app.scraper import create_http_client
from tests.helpers import FakeClock, FakeFetch, build_service


def _make_raw_entry(
    idx: int,
    *,
    rate: str = "8.5",
    title: str | None = None,
    douban_id: str | None = None,
) -> dict[str, object]:
    item_id = douban_id or str(38000000 + idx)
    return {
        "id": item_id,
        "title": title or f"电影 {idx}",
        "rate": rate,
        "star": "45",
        "url": f"https://movie.douban.com/subject/{item_id}/",
        "cover": f"https://img3.doubanio.com/view/photo/s_ratio_poster/public/p{idx}.jpg",
        "directors": [f"导演 {idx}"],
        "casts": [f"演员 A{idx}", f"演员 B{idx}"],
    }


def _make_items(
    count: int, *, year_range: str = "2026,2026", base_rate: float = 9.5
) -> list[NewFilmItem]:
    items: list[NewFilmItem] = []
    for i in range(1, count + 1):
        rating = round(max(1.0, base_rate - (i - 1) * 0.05), 1)
        items.append(
            NewFilmItem(
                rank=i,
                douban_id=str(39000000 + i),
                title=f"新片 {i}",
                url=f"https://movie.douban.com/subject/{39000000 + i}/",
                cover_url=f"https://img3.doubanio.com/p{i}.jpg",
                rating=rating,
                star="45",
                directors=[f"导演 {i}"],
                casts=[f"主演 {i}"],
                year_range=year_range,
            )
        )
    return items


class _FakeTop100Fetch:
    def __init__(self, items: list[NewFilmItem] | None = None) -> None:
        self.items = items if items is not None else _make_items(100)
        self.calls: list[str] = []
        self.error: UpstreamError | None = None
        self.gate: asyncio.Event | None = None

    async def __call__(self, year_range: str) -> list[NewFilmItem]:
        self.calls.append(year_range)
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return list(self.items)


def test_normalize_year_range_variants() -> None:
    current = datetime.now(UTC).year
    assert default_year_range() == f"{current},{current}"
    assert normalize_year_range(None) == f"{current},{current}"
    assert normalize_year_range("") == f"{current},{current}"
    assert normalize_year_range("2026") == "2026,2026"
    assert normalize_year_range("2025-2026") == "2025,2026"
    assert normalize_year_range(" 2024 , 2026 ") == "2024,2026"


@pytest.mark.parametrize("raw", ["abc", "2026-2024", "1800", "2099"])
def test_normalize_year_range_rejects_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_year_range(raw)


def test_parse_new_search_items_filters_duplicates_and_unrated() -> None:
    payload = {
        "data": [
            _make_raw_entry(1, rate="9.1"),
            _make_raw_entry(2, rate=""),
            _make_raw_entry(3, rate="0"),
            _make_raw_entry(4, rate="11.0"),
            _make_raw_entry(5, rate="8.4", douban_id="38000001"),
            _make_raw_entry(6, rate="8.2"),
        ]
    }
    seen: set[str] = set()
    items, raw_count = parse_new_search_items(payload, year_range="2026,2026", seen_ids=seen)

    assert raw_count == 6
    assert [item.title for item in items] == ["电影 1", "电影 6"]
    assert items[0].directors == ["导演 1"]
    assert items[0].casts == ["演员 A1", "演员 B1"]


def test_parse_new_search_items_raises_without_data_list() -> None:
    with pytest.raises(UpstreamError):
        parse_new_search_items({"msg": "blocked"}, year_range="2026,2026", seen_ids=set())


def test_scraper_paginates_sorts_and_ranks() -> None:
    requests_seen: list[str] = []

    async def handler(request: httpx2.Request) -> httpx2.Response:
        start = int(request.url.params["start"])
        requests_seen.append(str(start))
        if start == 0:
            return httpx2.Response(
                200,
                json={"data": [_make_raw_entry(1, rate="7.5"), _make_raw_entry(2, rate="9.2")]},
            )
        return httpx2.Response(200, json={"data": []})

    async def run() -> list[NewFilmItem]:
        async with create_http_client(transport=httpx2.MockTransport(handler)) as client:
            scraper = DoubanTop100Scraper(client, page_size=2, max_items=5, page_delay_seconds=0)
            return await scraper.fetch_top100("2026,2026")

    movies = asyncio.run(run())
    assert requests_seen == ["0", "2"]
    assert [(m.rank, m.title, m.rating) for m in movies] == [
        (1, "电影 2", 9.2),
        (2, "电影 1", 7.5),
    ]


def test_scraper_retries_on_503_and_stops_on_403() -> None:
    calls = 0

    async def retry_handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx2.Response(503)
        return httpx2.Response(200, json={"data": [_make_raw_entry(1, rate="8.8")]})

    async def run_retry() -> list[NewFilmItem]:
        async with create_http_client(transport=httpx2.MockTransport(retry_handler)) as client:
            scraper = DoubanTop100Scraper(
                client,
                retries=1,
                retry_backoff_seconds=0,
                page_delay_seconds=0,
            )
            return await scraper.fetch_top100("2026,2026")

    movies = asyncio.run(run_retry())
    assert calls == 2
    assert len(movies) == 1

    async def forbidden_handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403)

    async def run_forbidden() -> None:
        async with create_http_client(transport=httpx2.MockTransport(forbidden_handler)) as client:
            scraper = DoubanTop100Scraper(client, retries=2, page_delay_seconds=0)
            await scraper.fetch_top100("2026,2026")

    with pytest.raises(UpstreamError, match="HTTP 403"):
        asyncio.run(run_forbidden())


def test_service_caches_per_year_coalesces_and_serves_stale() -> None:
    clock = FakeClock()
    fake = _FakeTop100Fetch()
    service = Top100Service(fake, ttl_seconds=60, clock=clock)

    async def run() -> None:
        # 并发请求只抓取一次
        first, second = await asyncio.gather(
            service.get_top100(year_range="2026", limit=5),
            service.get_top100(year_range="2026", limit=10),
        )
        assert first.count == 5
        assert second.count == 10
        assert len(fake.calls) == 1

        # 不同年份范围独立缓存
        await service.get_top100(year_range="2025")
        assert fake.calls == ["2026,2026", "2025,2025"]

        # 过期后上游失败返回旧缓存并标记 stale=True
        clock.advance(120)
        fake.error = UpstreamError("upstream down")
        stale = await service.get_top100(year_range="2026", limit=3)
        assert stale.stale is True
        assert stale.count == 3

        # 显式 refresh=True 成功时更新缓存
        fake.error = None
        fresh = await service.get_top100(year_range="2026", refresh=True)
        assert fresh.stale is False
        assert fresh.count == 100

    asyncio.run(run())


def test_top100_api_and_page_routes() -> None:
    fake_top100 = _FakeTop100Fetch()
    top100_service = Top100Service(fake_top100, ttl_seconds=600)
    settings = Settings(_env_file=None, api_prefix="/api/v1")
    app = create_app(
        settings=settings,
        service=build_service(FakeFetch()),
        top100_service=top100_service,
    )

    with TestClient(app) as client:
        page = client.get("/top100")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        assert "豆瓣新片评分榜" in page.text
        assert 'content="/api/v1"' in page.text

        resp = client.get("/api/v1/movies/top100", params={"year": "2026", "limit": 20})
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["year_range"] == "2026,2026"
        assert payload["count"] == 20
        assert payload["stale"] is False
        assert payload["items"][0]["rank"] == 1

        bad_year = client.get("/api/v1/movies/top100", params={"year": "bad"})
        assert bad_year.status_code == 400
        assert bad_year.json()["error"]["code"] == "bad_request"

        bad_limit = client.get("/api/v1/movies/top100", params={"limit": 101})
        assert bad_limit.status_code == 422
        assert bad_limit.json()["error"]["code"] == "validation_error"

        fake_top100.error = UpstreamError("Douban returned HTTP 403")
        fail = client.get("/api/v1/movies/top100", params={"year": "2025"})
        assert fail.status_code == 502
        assert fail.json() == {
            "error": {"code": "upstream_error", "message": "Douban returned HTTP 403"}
        }
