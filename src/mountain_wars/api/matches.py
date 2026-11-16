"""Match endpoints (M3 subset)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, Path, Query

from mountain_wars.api.deps import db_conn
from mountain_wars.services import matches as svc
from mountain_wars.services.matches import ServiceError

router = APIRouter(tags=["matches"])


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    return token


@router.post("/matches")
def create_match(payload: dict[str, Any], conn: psycopg.Connection = Depends(db_conn)) -> dict:
    bot_id = payload.get("bot_id")
    secret = payload.get("secret")
    if not bot_id or not secret:
        # M3: require bot identity in body for match creation
        raise ServiceError(401, "unauthorized", "Missing bot credentials")
    return svc.create_match(
        conn,
        request=payload,
        creator_bot_id=str(bot_id),
        creator_secret=str(secret),
    )


@router.get("/matches")
def list_matches(
    state: str | None = Query(default=None), conn: psycopg.Connection = Depends(db_conn)
) -> dict:
    return {"matches": svc.list_matches(conn, state=state)}


@router.get("/matches/{match_id}")
def get_match(match_id: UUID = Path(...), conn: psycopg.Connection = Depends(db_conn)) -> dict:
    return svc.get_match(conn, match_id)


@router.post("/matches/{match_id}/join")
def join_match(
    match_id: UUID,
    payload: dict[str, Any],
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    bot_id = payload.get("bot_id")
    secret = payload.get("secret")
    if not bot_id or not secret:
        raise ServiceError(401, "unauthorized", "Invalid bot credentials")
    return svc.join_match(conn, match_id, str(bot_id), str(secret))


@router.post("/matches/{match_id}/start")
def start_match(
    match_id: UUID,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.start_match(conn, match_id, auth)


@router.get("/matches/{match_id}/state")
def get_state(
    match_id: UUID,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.get_state(conn, match_id, auth)


@router.get("/matches/{match_id}/spectator-token")
def get_spectator_token(
    match_id: UUID,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.get_or_mint_spectator_token(conn, match_id, auth)


@router.post("/matches/{match_id}/spectator-token")
def rotate_spectator_token(
    match_id: UUID,
    payload: dict[str, Any] | None = None,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.rotate_spectator_token(conn, match_id, auth)
