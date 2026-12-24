from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.constants import TOP100_LIMIT, TOP_LIMIT
from app.dependencies import MovieServiceDep, Top100ServiceDep
from app.releases import normalize_year_range
from app.schemas import Top100MoviesResponse, TopMoviesResponse

router = APIRouter(prefix="/movies", tags=["movies"])

LimitQuery = Annotated[
    int,
    Query(ge=1, le=TOP_LIMIT, description="返回条数（1-10），默认 10"),
]
Top100LimitQuery = Annotated[
    int,
    Query(ge=1, le=TOP100_LIMIT, description="返回条数（1-100），默认 100"),
]
YearQuery = Annotated[
    str | None,
    Query(
        description="年份范围，支持单年（如 2026）或区间（如 2025-2026），默认为当前年份",
    ),
]
RefreshQuery = Annotated[
    bool,
    Query(description="为 true 时忽略缓存并重新抓取豆瓣"),
]

_UPSTREAM_ERROR_RESPONSE = {502: {"description": "上游豆瓣访问失败或页面解析失败，且没有可用缓存"}}


@router.get(
    "/top",
    response_model=TopMoviesResponse,
    summary="获取豆瓣新片榜 Top N",
    description="抓取豆瓣电影排行榜「新片榜」，按页面顺序返回前 N 名（默认 10 名）。",
    responses=_UPSTREAM_ERROR_RESPONSE,
)
async def get_top_movies(
    service: MovieServiceDep,
    limit: LimitQuery = TOP_LIMIT,
    refresh: RefreshQuery = False,
) -> TopMoviesResponse:
    return await service.get_top(limit=limit, refresh=refresh)


@router.get(
    "/top10",
    response_model=TopMoviesResponse,
    summary="获取豆瓣新片榜前 10 名",
    description="等价于 GET /api/v1/movies/top?limit=10，返回豆瓣「新片榜」全部 10 部电影评分。",
    responses=_UPSTREAM_ERROR_RESPONSE,
)
async def get_top10_movies(
    service: MovieServiceDep,
    refresh: RefreshQuery = False,
) -> TopMoviesResponse:
    return await service.get_top(limit=TOP_LIMIT, refresh=refresh)


@router.get(
    "/top100",
    response_model=Top100MoviesResponse,
    summary="获取豆瓣新片 Top 100 评分排行",
    description=(
        "通过豆瓣选电影接口分页抓取指定年份电影，按评分降序返回最多 100 部影片。"
        "内置按年份范围的内存 TTL 缓存、并发合并与旧缓存兜底。"
    ),
    responses={
        **_UPSTREAM_ERROR_RESPONSE,
        400: {"description": "year 参数格式不合法"},
    },
)
async def get_top100_movies(
    service: Top100ServiceDep,
    limit: Top100LimitQuery = TOP100_LIMIT,
    year: YearQuery = None,
    refresh: RefreshQuery = False,
) -> Top100MoviesResponse:
    try:
        normalized = normalize_year_range(year)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await service.get_top100(year_range=normalized, limit=limit, refresh=refresh)
