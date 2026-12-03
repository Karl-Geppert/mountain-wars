"""FastAPI application entrypoint."""

from __future__ import annotations

import time as _time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from mountain_wars.api.actions import router as actions_router
from mountain_wars.api.attacks import router as attacks_router
from mountain_wars.api.bots import router as bots_router
from mountain_wars.api.errors import (
    generic_error_handler,
    http_exception_handler,
    service_error_handler,
    validation_error_handler,
)
from mountain_wars.api.matches import router as matches_router
from mountain_wars.config import Settings, get_settings
from mountain_wars.logging import configure_logging, get_logger
from mountain_wars.services.matches import ServiceError


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application lifespan hooks."""

    settings: Settings = app.state.settings
    configure_logging(settings)
    logger = get_logger(__name__)
    logger.info("app.startup", app_name=settings.app_name, environment=settings.environment)
    try:
        yield
    finally:
        logger.info("app.shutdown", app_name=settings.app_name)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""

    resolved_settings = settings or get_settings()
    app = FastAPI(
        title=resolved_settings.app_name,
        debug=resolved_settings.debug,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings

    @app.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        structlog.contextvars.clear_contextvars()
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        structlog.contextvars.bind_contextvars(request_id=req_id)
        path = request.url.path
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "matches":
            structlog.contextvars.bind_contextvars(match_id=parts[1])
        start = _time.perf_counter()
        response = await call_next(request)
        elapsed = _time.perf_counter() - start
        from mountain_wars import metrics as mw_metrics

        mw_metrics.API_LATENCY_SLO_RATIO.set(1.0 if elapsed < 0.5 else 0.0)
        response.headers["x-request-id"] = req_id
        return response
    app.add_exception_handler(ServiceError, service_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    from fastapi import HTTPException
    from starlette.exceptions import HTTPException as StarletteHTTPException
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, generic_error_handler)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics", tags=["observability"])
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    app.include_router(bots_router)
    app.include_router(matches_router)
    app.include_router(actions_router)
    app.include_router(attacks_router)

    static_dir = Path(__file__).parent / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/war-room", include_in_schema=False)
    async def war_room() -> RedirectResponse:
        return RedirectResponse(url="/static/war-room.html")

    return app


app = create_app()
