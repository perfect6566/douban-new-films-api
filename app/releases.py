from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.constants import (
    NEW_FILMS_LIST_NAME,
    NEW_SEARCH_SOURCE_URL,
    TOP100_LIMIT,
    TOP100_PAGE_SIZE,
)
from app.errors import UpstreamError
from app.schemas import NewFilmItem, Top100MoviesResponse

logger = logging.getLogger(__name__)

PAGE_PATH = Path(__file__).parent / "templates" / "new-films.html"

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_YEAR_RANGE_RE = re.compile(r"^\s*(\d{4})(?:\s*[-,]\s*(\d{4}))?\s*$")
_DEFAULT_MAX_PAGES = 8
_PAGE_DELAY_SECONDS = 0.2

Top100Fetcher = Callable[[str], Awaitable[list[NewFilmItem]]]
MonotonicClock = Callable[[], float]
UtcNow = Callable[[], datetime]

router = APIRouter()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def default_year_range() -> str:
    """默认年份范围为当前公历年份（YYYY,YYYY）。"""
    year = _utc_now().year
    return f"{year},{year}"


def normalize_year_range(raw: str | None) -> str:
    """校验并规范化年份范围参数，支持 '2026'、'2025-2026' 或 '2025,2026'。"""
    if raw is None or not raw.strip():
        return default_year_range()

    match = _YEAR_RANGE_RE.match(raw)
    if match is None:
        raise ValueError("year must be in format YYYY or YYYY-YYYY (e.g. 2026 or 2025-2026)")

    start_year = int(match.group(1))
    end_year = int(match.group(2)) if match.group(2) else start_year
    max_allowed = _utc_now().year + 1

    if not (1900 <= start_year <= max_allowed and 1900 <= end_year <= max_allowed):
        raise ValueError(f"year must be between 1900 and {max_allowed}")
    if start_year > end_year:
        raise ValueError("start year must be less than or equal to end year")

    return f"{start_year},{end_year}"


def _clean_people(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(name).strip() for name in value if str(name).strip()]


def parse_new_search_items(
    payload: dict[str, Any],
    *,
    year_range: str,
    seen_ids: set[str],
    max_items: int = TOP100_LIMIT,
) -> tuple[list[NewFilmItem], int]:
    """解析豆瓣 new_search_subjects 单页 JSON 响应。

    返回 (新增有效电影列表, 原始条数)。
    """
    raw_items = payload.get("data")
    if not isinstance(raw_items, list):
        raise UpstreamError(
            "Douban search API returned an unexpected payload (missing 'data' list)"
        )

    parsed: list[NewFilmItem] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue

        douban_id = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        title = str(entry.get("title") or "").strip()
        if not douban_id or not url or not title or douban_id in seen_ids:
            continue

        raw_rate = entry.get("rate")
        try:
            rating = float(raw_rate)
        except (TypeError, ValueError):
            continue
        if not (0.0 < rating <= 10.0):
            continue

        raw_cover = str(entry.get("cover") or "").strip()
        cover_url = raw_cover if raw_cover.startswith(("http://", "https://")) else None
        raw_star = entry.get("star")
        star = str(raw_star).strip() if raw_star not in (None, "") else None

        seen_ids.add(douban_id)
        parsed.append(
            NewFilmItem(
                # 先填临时 rank，全部合并并按评分排序后统一重编号
                rank=1,
                douban_id=douban_id,
                title=title,
                url=url,
                cover_url=cover_url,
                rating=rating,
                star=star,
                directors=_clean_people(entry.get("directors")),
                casts=_clean_people(entry.get("casts")),
                year_range=year_range,
            )
        )
        if len(seen_ids) >= max_items:
            break

    return parsed, len(raw_items)


def _rank_items(items: list[NewFilmItem], limit: int = TOP100_LIMIT) -> list[NewFilmItem]:
    ordered = sorted(items, key=lambda item: (-item.rating, item.title))
    top = ordered[:limit]
    return [item.model_copy(update={"rank": idx}) for idx, item in enumerate(top, start=1)]


class DoubanTop100Scraper:
    """分页抓取豆瓣选电影接口，获取指定年份按评分排序的新片 Top 100。"""

    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        source_url: str = NEW_SEARCH_SOURCE_URL,
        max_items: int = TOP100_LIMIT,
        max_pages: int = _DEFAULT_MAX_PAGES,
        page_size: int = TOP100_PAGE_SIZE,
        retries: int = 0,
        retry_backoff_seconds: float = 0.0,
        page_delay_seconds: float = _PAGE_DELAY_SECONDS,
    ) -> None:
        if retries < 0:
            raise ValueError("retries must be >= 0")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds must be >= 0")
        if max_items < 1:
            raise ValueError("max_items must be >= 1")
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1")

        self._client = client
        self._source_url = source_url
        self._max_items = max_items
        self._max_pages = max_pages
        self._page_size = page_size
        self._retries = retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._page_delay_seconds = page_delay_seconds

    async def _fetch_page(self, *, year_range: str, start: int) -> dict[str, Any]:
        attempts = self._retries + 1
        last_error = "unknown error"
        params = {
            "sort": "S",
            "range": "0,10",
            "tags": "电影",
            "start": start,
            "year_range": year_range,
        }
        headers = {"Referer": "https://movie.douban.com/explore"}

        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.get(
                    self._source_url,
                    params=params,
                    headers=headers,
                )
            except httpx2.TimeoutException as exc:
                last_error = f"request timed out ({exc.__class__.__name__})"
                logger.warning(
                    "Douban top100 page start=%d attempt %d/%d failed: %s",
                    start,
                    attempt,
                    attempts,
                    last_error,
                )
            except httpx2.HTTPError as exc:
                last_error = f"network error ({exc.__class__.__name__})"
                logger.warning(
                    "Douban top100 page start=%d attempt %d/%d failed: %s",
                    start,
                    attempt,
                    attempts,
                    last_error,
                )
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise UpstreamError(
                            "Douban search API returned invalid JSON "
                            "(possible anti-bot page or layout change)"
                        ) from exc
                    if not isinstance(payload, dict):
                        raise UpstreamError("Douban search API returned non-object JSON")
                    return payload

                last_error = f"HTTP {response.status_code}"
                if response.status_code not in _RETRYABLE_STATUS_CODES:
                    raise UpstreamError(f"Douban returned HTTP {response.status_code}")
                logger.warning(
                    "Douban top100 page start=%d attempt %d/%d failed: HTTP %d",
                    start,
                    attempt,
                    attempts,
                    response.status_code,
                )

            if attempt < attempts and self._retry_backoff_seconds > 0:
                await asyncio.sleep(self._retry_backoff_seconds * attempt)

        raise UpstreamError(
            f"Failed to fetch Douban top100 after {attempts} attempt(s): {last_error}"
        )

    async def fetch_top100(self, year_range: str) -> list[NewFilmItem]:
        collected: list[NewFilmItem] = []
        seen_ids: set[str] = set()

        for page in range(self._max_pages):
            start = page * self._page_size
            payload = await self._fetch_page(year_range=year_range, start=start)
            batch, raw_count = parse_new_search_items(
                payload,
                year_range=year_range,
                seen_ids=seen_ids,
                max_items=self._max_items,
            )
            collected.extend(batch)

            if len(collected) >= self._max_items or raw_count < self._page_size:
                break
            if self._page_delay_seconds > 0:
                await asyncio.sleep(self._page_delay_seconds)

        if not collected:
            raise UpstreamError(f"No rated Douban movies found for year range {year_range}")

        ranked = _rank_items(collected, limit=self._max_items)
        logger.info(
            "Fetched %d Douban movies for year range %s",
            len(ranked),
            year_range,
        )
        return ranked


@dataclass
class _CacheEntry:
    items: tuple[NewFilmItem, ...]
    fetched_at: datetime
    expires_at: float
    generation: int


class Top100Service:
    """豆瓣新片 Top 100 查询服务：按年份范围缓存、并发合并、旧缓存兜底。"""

    def __init__(
        self,
        fetch_top100: Top100Fetcher,
        *,
        ttl_seconds: float = 600,
        serve_stale_on_error: bool = True,
        source_url: str = NEW_SEARCH_SOURCE_URL,
        list_name: str = NEW_FILMS_LIST_NAME,
        clock: MonotonicClock = time.monotonic,
        utcnow: UtcNow = _utc_now,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be >= 0")

        self._fetch_top100 = fetch_top100
        self._ttl_seconds = ttl_seconds
        self._serve_stale_on_error = serve_stale_on_error
        self._source_url = source_url
        self._list_name = list_name
        self._clock = clock
        self._utcnow = utcnow

        self._cache: dict[str, _CacheEntry] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def _is_fresh(self, entry: _CacheEntry | None) -> bool:
        return entry is not None and self._clock() < entry.expires_at

    def _build_response(
        self,
        year_range: str,
        items: tuple[NewFilmItem, ...],
        fetched_at: datetime,
        *,
        limit: int,
        stale: bool,
    ) -> Top100MoviesResponse:
        selected = list(items[:limit])
        return Top100MoviesResponse(
            list_name=self._list_name,
            source_url=self._source_url,
            year_range=year_range,
            fetched_at=fetched_at,
            count=len(selected),
            stale=stale,
            items=selected,
        )

    async def get_top100(
        self,
        *,
        year_range: str | None = None,
        limit: int = TOP100_LIMIT,
        refresh: bool = False,
    ) -> Top100MoviesResponse:
        if not 1 <= limit <= TOP100_LIMIT:
            raise ValueError(f"limit must be between 1 and {TOP100_LIMIT}")

        normalized = normalize_year_range(year_range)
        entry = self._cache.get(normalized)
        if not refresh and self._is_fresh(entry):
            assert entry is not None
            return self._build_response(
                normalized, entry.items, entry.fetched_at, limit=limit, stale=False
            )

        observed_generation = entry.generation if entry is not None else 0
        lock = self._get_lock(normalized)
        async with lock:
            entry = self._cache.get(normalized)
            if self._is_fresh(entry) and (not refresh or entry.generation != observed_generation):
                assert entry is not None
                return self._build_response(
                    normalized, entry.items, entry.fetched_at, limit=limit, stale=False
                )

            try:
                fetched = await self._fetch_top100(normalized)
                movies = tuple(fetched)[:TOP100_LIMIT]
                if not movies:
                    raise UpstreamError("Movie source returned an empty list")
            except UpstreamError as exc:
                if self._serve_stale_on_error and entry is not None:
                    logger.warning(
                        "Serving stale cached top100 list (%s) after upstream failure: %s",
                        normalized,
                        exc.message,
                    )
                    return self._build_response(
                        normalized, entry.items, entry.fetched_at, limit=limit, stale=True
                    )
                raise

            now = self._utcnow()
            next_gen = (entry.generation if entry is not None else 0) + 1
            self._cache[normalized] = _CacheEntry(
                items=movies,
                fetched_at=now,
                expires_at=self._clock() + self._ttl_seconds,
                generation=next_gen,
            )
            return self._build_response(normalized, movies, now, limit=limit, stale=False)


@router.get("/top100", include_in_schema=False, response_class=HTMLResponse)
async def top100_page(request: Request) -> HTMLResponse:
    """豆瓣新片 Top 100 评分排行页面。"""
    api_prefix = html.escape(request.app.state.settings.api_prefix.rstrip("/"), quote=True)
    content = PAGE_PATH.read_text(encoding="utf-8").replace("__API_PREFIX__", api_prefix)
    return HTMLResponse(content=content)
