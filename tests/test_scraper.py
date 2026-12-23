from __future__ import annotations

import asyncio

import httpx2
import pytest

from app.constants import SOURCE_URL
from app.errors import UpstreamError
from app.schemas import Movie
from app.scraper import (
    DEFAULT_HEADERS,
    DoubanScraper,
    create_http_client,
    parse_new_films,
)


def _row_html(
    *,
    title: str,
    rating: str | None,
    alt_title: str = "",
    rating_count: str = "(1200人评价)",
    info: str = "2026-01-01(中国大陆) / 导演 / 演员 / 120分钟 / 剧情",
    href: str = "https://movie.douban.com/subject/1/",
    cover: str | None = "https://img.example.com/1.jpg",
    poster_title: str | None = None,
) -> str:
    alt = f' / <span class="alt-title">{alt_title}</span>' if alt_title else ""
    rating_span = f'<span class="rating_nums">{rating or ""}</span>'
    image = f'<img src="{cover}" />' if cover is not None else ""
    poster_attr = title if poster_title is None else poster_title
    return f"""
    <tr class="item">
      <td><a class="nbg" href="{href}" title="{poster_attr}">{image}</a></td>
      <td>
        <div class="pl2">
          <a href="{href}">{title}{alt}</a>
          <p>{info}</p>
          <div class="star">{rating_span}<span class="pl">{rating_count}</span></div>
        </div>
      </td>
    </tr>
    """


def _page(*rows: str) -> str:
    return (
        '<html><body><div class="dou-list"><table>' + "".join(rows) + "</table></div></body></html>"
    )


def _fetch_with_transport(
    transport: httpx2.AsyncBaseTransport,
    *,
    retries: int = 0,
) -> list[Movie]:
    async def scenario() -> list[Movie]:
        async with create_http_client(timeout=5.0, transport=transport) as client:
            scraper = DoubanScraper(client, retries=retries, retry_backoff_seconds=0)
            return await scraper.fetch_new_films()

    return asyncio.run(scenario())


# ---------------------------------------------------------------------------
# HTML 解析
# ---------------------------------------------------------------------------


def test_parse_real_chart_page_returns_top_ten(chart_html: str) -> None:
    movies = parse_new_films(chart_html)

    assert len(movies) == 10
    assert [movie.rank for movie in movies] == list(range(1, 11))

    first = movies[0]
    assert first.title == "一切如你所见"
    assert first.alternative_titles == ["袒裎相见(台)", "你能看见一切"]
    assert first.url == "https://movie.douban.com/subject/38643086/"
    assert first.cover_url == (
        "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p2936729175.jpg"
    )
    assert first.rating == 8.4
    assert first.rating_count == 55111
    assert first.year == 2026
    assert "犯罪 / 纪录片 / 英语" in first.info

    last = movies[-1]
    assert last.rank == 10
    assert last.title == "欢迎来龙餐馆"
    assert last.rating == 8.7
    assert last.rating_count == 925306


def test_parse_respects_max_items(chart_html: str) -> None:
    movies = parse_new_films(chart_html, max_items=3)

    assert len(movies) == 3
    assert [movie.rank for movie in movies] == [1, 2, 3]


def test_parse_skips_unrated_and_malformed_rows() -> None:
    page = _page(
        _row_html(title="暂无评分", rating=None),
        '<tr class="item"><td>broken row</td></tr>',
        _row_html(
            title="有效电影",
            rating="8.5",
            alt_title="Valid Title / 英文名",
            rating_count="(12,345人评价)",
            info="2024-05-01(法国) / 导演 / 120分钟 / 剧情",
            href="//movie.douban.com/subject/42/",
            cover="//img.example.com/42.jpg",
        ),
    )

    movies = parse_new_films(page)

    assert len(movies) == 1
    movie = movies[0]
    assert movie.rank == 1
    assert movie.title == "有效电影"
    assert movie.alternative_titles == ["Valid Title", "英文名"]
    assert movie.url == "https://movie.douban.com/subject/42/"
    assert movie.cover_url == "https://img.example.com/42.jpg"
    assert movie.rating == 8.5
    assert movie.rating_count == 12345
    assert movie.year == 2024


def test_parse_row_without_optional_fields() -> None:
    page = _page(
        _row_html(
            title="A &amp; B",
            rating="8.0",
            cover=None,
            rating_count="",
            info="",
        )
    )

    movie = parse_new_films(page)[0]

    assert movie.title == "A & B"
    assert movie.alternative_titles == []
    assert movie.cover_url is None
    assert movie.rating == 8.0
    assert movie.rating_count == 0
    assert movie.year is None
    assert movie.info == ""


def test_parse_title_falls_back_to_anchor_text() -> None:
    page = _page(
        _row_html(
            title="有效电影",
            poster_title="",
            rating="8.2",
            alt_title="Valid Title",
        )
    )

    movie = parse_new_films(page)[0]

    assert movie.title == "有效电影"


def test_parse_raises_when_list_missing() -> None:
    with pytest.raises(UpstreamError, match="new-films list"):
        parse_new_films("<html><body><h1>检测到有异常请求</h1></body></html>")


def test_parse_raises_when_no_rated_movies() -> None:
    with pytest.raises(UpstreamError, match="no rated movies"):
        parse_new_films(_page(_row_html(title="暂无评分", rating=None)))


# ---------------------------------------------------------------------------
# HTTP 抓取（使用 MockTransport，不访问真实网络）
# ---------------------------------------------------------------------------


def test_fetch_requests_chart_with_browser_headers(chart_html: str) -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, text=chart_html)

    movies = _fetch_with_transport(httpx2.MockTransport(handler))

    assert len(movies) == 10
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == SOURCE_URL
    assert request.headers["user-agent"] == DEFAULT_HEADERS["User-Agent"]
    assert "zh-CN" in request.headers["accept-language"]
    assert request.headers["referer"] == "https://movie.douban.com/"


def test_fetch_retries_retryable_status_then_succeeds(chart_html: str) -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx2.Response(503)
        return httpx2.Response(200, text=chart_html)

    movies = _fetch_with_transport(httpx2.MockTransport(handler), retries=2)

    assert calls == 3
    assert len(movies) == 10


def test_fetch_does_not_retry_non_retryable_status() -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(403)

    with pytest.raises(UpstreamError, match="HTTP 403"):
        _fetch_with_transport(httpx2.MockTransport(handler), retries=2)
    assert calls == 1


def test_fetch_raises_after_exhausting_retries() -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(503)

    with pytest.raises(UpstreamError, match="after 2 attempt") as exc_info:
        _fetch_with_transport(httpx2.MockTransport(handler), retries=1)

    assert calls == 2
    assert "HTTP 503" in str(exc_info.value)


def test_fetch_retries_timeout_then_succeeds(chart_html: str) -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx2.ReadTimeout("simulated timeout")
        return httpx2.Response(200, text=chart_html)

    movies = _fetch_with_transport(httpx2.MockTransport(handler), retries=1)

    assert calls == 2
    assert len(movies) == 10


def test_fetch_does_not_retry_parse_error() -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(200, text="<html><body>access blocked</body></html>")

    with pytest.raises(UpstreamError, match="new-films list"):
        _fetch_with_transport(httpx2.MockTransport(handler), retries=2)
    assert calls == 1
