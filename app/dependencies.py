from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.service import MovieService


def get_movie_service(request: Request) -> MovieService:
    service: MovieService | None = getattr(request.app.state, "movie_service", None)
    if service is None:
        raise RuntimeError("MovieService has not been initialized")
    return service


MovieServiceDep = Annotated[MovieService, Depends(get_movie_service)]
