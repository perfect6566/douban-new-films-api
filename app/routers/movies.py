from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.constants import TOP_LIMIT
from app.dependencies import MovieServiceDep
from app.schemas import TopMoviesResponse

router = APIRouter(prefix="/movies", tags=["movies"])

LimitQuery = Annotated[
    int,
    Query(ge=1, le=TOP_LIMIT, description="返回条数（1-10），默认 10"),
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
