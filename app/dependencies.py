from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.releases import Top100Service
from app.service import MovieService


def get_movie_service(request: Request) -> MovieService:
    service: MovieService | None = getattr(request.app.state, "movie_service", None)
    if service is None:
        raise RuntimeError("MovieService has not been initialized")
    return service


def get_top100_service(request: Request) -> Top100Service:
    service: Top100Service | None = getattr(request.app.state, "top100_service", None)
    if service is None:
        raise RuntimeError("Top100Service has not been initialized")
    return service


MovieServiceDep = Annotated[MovieService, Depends(get_movie_service)]
Top100ServiceDep = Annotated[Top100Service, Depends(get_top100_service)]
