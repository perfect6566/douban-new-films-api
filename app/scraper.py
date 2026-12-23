from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import urljoin

import httpx2
from bs4 import BeautifulSoup, Tag

from app.constants import SOURCE_URL, TOP_LIMIT
from app.errors import UpstreamError
from app.schemas import Movie

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    "Referer": "https://movie.douban.com/",
}

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_RATING_COUNT_RE = re.compile(r"\d[\d,]*")
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_ALT_TITLE_SEPARATOR_RE = re.compile(r"\s+/\s+")


def create_http_client(
    *,
    timeout: float = 10.0,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> httpx2.AsyncClient:
    """创建访问豆瓣用的异步 HTTP 客户端；测试时可注入 MockTransport。"""
    return httpx2.AsyncClient(
        headers=DEFAULT_HEADERS,
        timeout=timeout,
        follow_redirects=True,
        transport=transport,
    )


def _get_text(node: Tag | None) -> str:
    if node is None:
        return ""
    return " ".join(node.get_text(" ", strip=True).split())


def _parse_rating(text: str) -> float | None:
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    if 0.0 <= value <= 10.0:
        return value
    return None


def _parse_rating_count(text: str) -> int:
    match = _RATING_COUNT_RE.search(text)
    if match is None:
        return 0
    return int(match.group(0).replace(",", ""))


def _extract_title(row: Tag, link: Tag) -> str:
    poster = row.select_one("a.nbg")
    if poster is not None:
        title = str(poster.get("title") or "").strip()
        if title:
            return title

    text = _get_text(link)
    alt_node = link.select_one("span.alt-title")
    if alt_node is not None:
        alt_text = _get_text(alt_node)
        index = text.find(alt_text)
        if index > 0:
            text = text[:index].rstrip(" /")
    return text.strip(" /")


def _parse_row(row: Tag, rank: int) -> Movie | None:
    poster_link = row.select_one("a.nbg")
    detail_link = row.select_one("div.pl2 a")
    link = detail_link or poster_link
    if link is None:
        return None

    href = str(link.get("href") or "").strip()
    if not href:
        return None

    title = _extract_title(row, link)
    if not title:
        return None

    rating = _parse_rating(_get_text(row.select_one("span.rating_nums")))
    if rating is None:
        # 新片榜偶尔会出现暂无评分的条目，不应算作「评分前 10 名」
        return None

    alternative_titles: list[str] = []
    alt_node = row.select_one("span.alt-title")
    if alt_node is not None:
        alt_text = _get_text(alt_node)
        alternative_titles = [
            part.strip() for part in _ALT_TITLE_SEPARATOR_RE.split(alt_text) if part.strip()
        ]

    cover_url: str | None = None
    image = row.select_one("a.nbg img") or row.select_one("div.pl2 img")
    if image is not None:
        src = str(image.get("src") or image.get("data-original") or "").strip()
        if src and not src.startswith("data:"):
            cover_url = urljoin(SOURCE_URL, src)

    info = _get_text(row.select_one("div.pl2 p"))
    year_match = _YEAR_RE.search(info)
    rating_count_text = _get_text(row.select_one("div.star span.pl") or row.select_one("span.pl"))

    return Movie(
        rank=rank,
        title=title,
        alternative_titles=alternative_titles,
        url=urljoin(SOURCE_URL, href),
        cover_url=cover_url,
        rating=rating,
        rating_count=_parse_rating_count(rating_count_text),
        year=int(year_match.group(1)) if year_match else None,
        info=info,
    )


def parse_new_films(html: str, *, max_items: int = TOP_LIMIT) -> list[Movie]:
    """解析豆瓣电影排行榜页面中的「豆瓣新片榜」，按页面顺序返回最多 max_items 部电影。"""
    if max_items < 1:
        raise ValueError("max_items must be >= 1")

    soup = BeautifulSoup(html, "html.parser")
    rows = soup.select("div.dou-list tr.item")
    if not rows:
        raise UpstreamError(
            "Douban chart page did not contain the new-films list "
            "(layout changed or access blocked)"
        )

    movies: list[Movie] = []
    for row in rows:
        movie = _parse_row(row, rank=len(movies) + 1)
        if movie is None:
            logger.warning("Skipping malformed or unrated row while parsing Douban chart page")
            continue
        movies.append(movie)
        if len(movies) >= max_items:
            break

    if not movies:
        raise UpstreamError("Douban chart page contained no rated movies")
    return movies


class DoubanScraper:
    """从豆瓣电影排行榜页面抓取「豆瓣新片榜」。"""

    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        source_url: str = SOURCE_URL,
        max_items: int = TOP_LIMIT,
        retries: int = 0,
        retry_backoff_seconds: float = 0.0,
    ) -> None:
        if retries < 0:
            raise ValueError("retries must be >= 0")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds must be >= 0")
        if max_items < 1:
            raise ValueError("max_items must be >= 1")

        self._client = client
        self._source_url = source_url
        self._max_items = max_items
        self._retries = retries
        self._retry_backoff_seconds = retry_backoff_seconds

    async def fetch_new_films(self) -> list[Movie]:
        """请求豆瓣页面并解析榜单。网络错误、限流和 5xx 会按配置重试。"""
        attempts = self._retries + 1
        last_error = "unknown error"

        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.get(self._source_url)
            except httpx2.TimeoutException as exc:
                last_error = f"request timed out ({exc.__class__.__name__})"
                logger.warning(
                    "Douban request attempt %d/%d failed: %s", attempt, attempts, last_error
                )
            except httpx2.HTTPError as exc:
                last_error = f"network error ({exc.__class__.__name__})"
                logger.warning(
                    "Douban request attempt %d/%d failed: %s", attempt, attempts, last_error
                )
            else:
                if response.status_code == 200:
                    # 豆瓣页面固定为 UTF-8；强制按 UTF-8 解码，避免响应头缺少 charset 时乱码
                    html = response.content.decode("utf-8", errors="replace")
                    movies = parse_new_films(html, max_items=self._max_items)
                    logger.info("Fetched %d movies from Douban new-films chart", len(movies))
                    return movies

                last_error = f"HTTP {response.status_code}"
                if response.status_code not in _RETRYABLE_STATUS_CODES:
                    raise UpstreamError(f"Douban returned HTTP {response.status_code}")
                logger.warning(
                    "Douban request attempt %d/%d failed: HTTP %d",
                    attempt,
                    attempts,
                    response.status_code,
                )

            if attempt < attempts and self._retry_backoff_seconds > 0:
                await asyncio.sleep(self._retry_backoff_seconds * attempt)

        raise UpstreamError(
            f"Failed to fetch Douban chart after {attempts} attempt(s): {last_error}"
        )
