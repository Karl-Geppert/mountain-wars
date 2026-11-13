"""FastAPI application entrypoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from mountain_wars.api.actions import router as actions_router
from mountain_wars.api.attacks import router as attacks_router
from mountain_wars.api.bots import router as bots_router
from mountain_wars.api.errors import service_error_handler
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
    app.add_exception_handler(ServiceError, service_error_handler)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(bots_router)
    app.include_router(matches_router)
    app.include_router(actions_router)
    app.include_router(attacks_router)
    return app


app = create_app()
