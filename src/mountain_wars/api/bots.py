"""Bot endpoints."""

from __future__ import annotations

from typing import Any

import psycopg
from fastapi import APIRouter, Depends

from mountain_wars.api.deps import db_conn
from mountain_wars.services import matches as svc
from mountain_wars.services.matches import register_bot

router = APIRouter(tags=["bots"])


@router.post("/bots/register", status_code=201)
def register(
    payload: dict[str, Any] | None = None, conn: psycopg.Connection = Depends(db_conn)
) -> dict:
    if payload is None:
        raise svc.ServiceError(400, "bad_request", "Invalid registration payload")
    if not isinstance(payload, dict):
        raise svc.ServiceError(400, "bad_request", "Invalid registration payload")
    if set(payload.keys()) - {"name"}:
        raise svc.ServiceError(400, "bad_request", "Invalid registration payload")
    name = payload.get("name")
    if "name" in payload and not isinstance(name, str):
        raise svc.ServiceError(400, "bad_request", "Invalid registration payload")
    return register_bot(conn, name=name)


@router.get("/bots/{bot_id}/stats")
def get_aggregate_bot_stats(bot_id: str, conn: psycopg.Connection = Depends(db_conn)) -> dict:
    return svc.get_aggregate_bot_stats(conn, bot_id)
