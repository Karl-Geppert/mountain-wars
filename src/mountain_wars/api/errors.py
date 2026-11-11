"""API error handling."""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from mountain_wars.services.matches import ServiceError


async def service_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ServiceError):
        raise exc
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                **({"details": exc.details} if exc.details else {}),
            }
        },
    )
