from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(tags=["health"])


@router.get("/", include_in_schema=False, summary="服务信息")
async def root(request: Request) -> dict[str, str]:
    api_prefix: str = request.app.state.settings.api_prefix
    return {
        "name": request.app.title,
        "version": request.app.version,
        "docs": request.app.docs_url or "/docs",
        "top10": f"{api_prefix}/movies/top10",
    }


@router.get("/healthz", summary="健康检查")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
