"""API error handling."""

from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from mountain_wars import metrics
from mountain_wars.services.matches import ServiceError


def _match_id(request: Request) -> str:
    mid = request.path_params.get("match_id")
    return str(mid) if mid else "unknown"


async def service_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ServiceError):
        raise exc
    metrics.ERRORS_TOTAL.labels(match_id=_match_id(request), kind=exc.code).inc()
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


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    return JSONResponse(
        status_code=400,
        content={"error": {"code": "bad_request", "message": "Invalid request"}},
    )


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, (HTTPException, StarletteHTTPException)):
        raise exc
    status = exc.status_code
    code_map = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        409: "invalid_state",
        429: "rate_limit",
    }
    code = code_map.get(status, "bad_request")
    msg = exc.detail if isinstance(exc.detail, str) else "Request failed"
    headers = dict(getattr(exc, "headers", None) or {})
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": msg}},
        headers=headers or None,
    )


async def generic_error_handler(request: Request, exc: Exception) -> JSONResponse:
    metrics.ERRORS_TOTAL.labels(match_id=_match_id(request), kind="internal_error").inc()
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "internal_error", "message": "Internal server error"}},
    )
