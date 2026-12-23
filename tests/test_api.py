from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import UpstreamError
from app.main import create_app
from app.schemas import Movie
from app.scraper import parse_new_films
from app.service import MovieService
from tests.helpers import FakeClock, FakeFetch, build_service, make_movies


def _make_client(service: MovieService) -> TestClient:
    settings = Settings(_env_file=None, cache_ttl_seconds=600)
    app = create_app(settings=settings, service=service)
    return TestClient(app)


def test_top10_returns_real_parsed_movies(chart_html: str) -> None:
    async def fetch() -> list[Movie]:
        return parse_new_films(chart_html)

    service = build_service(fetch)
    with _make_client(service) as client:
        response = client.get("/api/v1/movies/top10")

    assert response.status_code == 200
    payload = response.json()
    assert payload["list_name"] == "豆瓣新片榜"
    assert payload["source_url"] == "https://movie.douban.com/chart"
    assert payload["fetched_at"].startswith("2026-12-23T08:00:00")
    assert payload["count"] == 10
    assert payload["stale"] is False
    assert len(payload["items"]) == 10
    assert payload["items"][0] == {
        "rank": 1,
        "title": "一切如你所见",
        "alternative_titles": ["袒裎相见(台)", "你能看见一切"],
        "url": "https://movie.douban.com/subject/38643086/",
        "cover_url": ("https://img9.doubanio.com/view/photo/s_ratio_poster/public/p2936729175.jpg"),
        "rating": 8.4,
        "rating_count": 55111,
        "year": 2026,
        "info": payload["items"][0]["info"],
    }
    assert "犯罪 / 纪录片 / 英语" in payload["items"][0]["info"]
    assert [item["rank"] for item in payload["items"]] == list(range(1, 11))


def test_top_supports_limit_and_uses_cache() -> None:
    fake = FakeFetch()
    service = build_service(fake)

    with _make_client(service) as client:
        limited = client.get("/api/v1/movies/top", params={"limit": 3})
        full = client.get("/api/v1/movies/top")

    assert limited.status_code == 200
    limited_payload = limited.json()
    assert limited_payload["count"] == 3
    assert [item["rank"] for item in limited_payload["items"]] == [1, 2, 3]

    assert full.status_code == 200
    assert full.json()["count"] == 10
    assert fake.calls == 1


def test_refresh_query_refetches_and_returns_new_data() -> None:
    fake = FakeFetch()
    service = build_service(fake)

    with _make_client(service) as client:
        first = client.get("/api/v1/movies/top10")
        fake.movies = make_movies(title_prefix="新榜单")
        second = client.get("/api/v1/movies/top10", params={"refresh": "true"})

    assert first.status_code == 200
    assert first.json()["items"][0]["title"] == "测试电影 1"
    assert second.status_code == 200
    assert second.json()["items"][0]["title"] == "新榜单 1"
    assert second.json()["stale"] is False
    assert fake.calls == 2


@pytest.mark.parametrize(
    ("limit", "error_type"),
    [(0, "greater_than_equal"), (11, "less_than_equal"), ("abc", "int_parsing")],
)
def test_top_rejects_invalid_limit(limit: object, error_type: str) -> None:
    fake = FakeFetch()
    service = build_service(fake)

    with _make_client(service) as client:
        response = client.get("/api/v1/movies/top", params={"limit": limit})

    assert response.status_code == 422
    payload = response.json()
    assert payload["error"]["code"] == "validation_error"
    assert payload["error"]["message"] == "Request validation failed"
    assert payload["error"]["details"][0]["field"] == "query.limit"
    assert payload["error"]["details"][0]["type"] == error_type
    assert fake.calls == 0


def test_upstream_failure_returns_502_when_no_cache() -> None:
    fake = FakeFetch()
    fake.error = UpstreamError("Douban returned HTTP 403")
    service = build_service(fake)

    with _make_client(service) as client:
        response = client.get("/api/v1/movies/top10")

    assert response.status_code == 502
    assert response.json() == {
        "error": {"code": "upstream_error", "message": "Douban returned HTTP 403"}
    }


def test_upstream_failure_serves_stale_cache_via_api() -> None:
    clock = FakeClock()
    fake = FakeFetch()
    service = build_service(fake, ttl_seconds=60, clock=clock)

    with _make_client(service) as client:
        first = client.get("/api/v1/movies/top10")
        clock.advance(120)
        fake.error = UpstreamError("Douban returned HTTP 503")
        stale = client.get("/api/v1/movies/top10")

    assert first.status_code == 200
    assert stale.status_code == 200
    assert stale.json()["stale"] is True
    assert stale.json()["fetched_at"] == first.json()["fetched_at"]
    assert stale.json()["items"] == first.json()["items"]


def test_healthz_and_root_info() -> None:
    service = build_service(FakeFetch())

    with _make_client(service) as client:
        health = client.get("/healthz")
        root = client.get("/")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert root.status_code == 200
    assert root.json() == {
        "name": "Douban Top 10 API",
        "version": "0.1.0",
        "docs": "/docs",
        "top10": "/api/v1/movies/top10",
    }


def test_unknown_route_returns_unified_404() -> None:
    with _make_client(build_service(FakeFetch())) as client:
        response = client.get("/api/v1/unknown")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not Found"}}


def test_openapi_documents_movie_endpoints() -> None:
    with _make_client(build_service(FakeFetch())) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "Douban Top 10 API"
    assert "/api/v1/movies/top" in schema["paths"]
    assert "/api/v1/movies/top10" in schema["paths"]
    assert "Movie" in schema["components"]["schemas"]
    assert "TopMoviesResponse" in schema["components"]["schemas"]


def test_app_starts_and_closes_default_http_client() -> None:
    app = create_app(settings=Settings(_env_file=None))

    with TestClient(app) as client:
        response = client.get("/healthz")
        assert app.state.movie_service is not None
        assert app.state.http_client is not None
        assert app.state.http_client.is_closed is False

    assert response.status_code == 200
    assert app.state.http_client.is_closed is True
