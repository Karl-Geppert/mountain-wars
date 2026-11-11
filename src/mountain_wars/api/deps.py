"""API dependencies."""

from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID

import psycopg
from fastapi import Header, Path

from mountain_wars.db.connection import get_conn
from mountain_wars.services.matches import ServiceError


def db_conn() -> Iterator[psycopg.Connection]:
    try:
        with get_conn() as conn:
            yield conn
    except RuntimeError as exc:
        raise ServiceError(503, "bad_request", str(exc)) from exc


def require_match_auth(
    match_id: UUID = Path(...),
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection | None = None,  # placeholder not used directly; see route usage
) -> str:
    # returns raw token; route will authenticate with conn
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    return authorization.split(" ", 1)[1].strip()
