"""Match endpoints (M3 subset)."""

from __future__ import annotations

from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Header, Path, Query, Request

from mountain_wars.api.deps import db_conn, parse_match_id
from mountain_wars.api.rate_limit import spectator_map_limiter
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


@router.post("/matches", status_code=201)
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
    if state is not None and state not in {"LOBBY", "ACTIVE", "FINISHED", "CANCELLED"}:
        raise ServiceError(400, "bad_request", "Invalid state filter")
    return {"matches": svc.list_matches(conn, state=state)}


@router.get("/matches/{match_id}")
def get_match(match_id: str = Path(...), conn: psycopg.Connection = Depends(db_conn)) -> dict:
    match_id = parse_match_id(match_id)
    return svc.get_match(conn, match_id)


@router.post("/matches/{match_id}/join")
def join_match(
    match_id: str,
    payload: dict[str, Any],
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    bot_id = payload.get("bot_id")
    secret = payload.get("secret")
    if not bot_id or not secret:
        raise ServiceError(401, "unauthorized", "Invalid bot credentials")
    return svc.join_match(conn, match_id, str(bot_id), str(secret))


@router.post("/matches/{match_id}/start")
def start_match(
    match_id: str,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.start_match(conn, match_id, auth)


@router.get("/matches/{match_id}/state")
def get_state(
    match_id: str,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.get_state(conn, match_id, auth)


@router.get("/matches/{match_id}/spectator-token")
def get_spectator_token(
    match_id: str,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.get_or_mint_spectator_token(conn, match_id, auth)


@router.post("/matches/{match_id}/spectator-token")
def rotate_spectator_token(
    match_id: str,
    payload: dict[str, Any] | None = None,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = svc.authenticate_match_token(conn, match_id, token)
    return svc.rotate_spectator_token(conn, match_id, auth)


@router.get("/matches/{match_id}/map/window")
def get_map_window(
    match_id: str,
    request: Request,
    q_min: int = Query(...),
    q_max: int = Query(...),
    r_min: int = Query(...),
    r_max: int = Query(...),
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    svc.authenticate_spectator_token(conn, match_id, token)
    client_ip = request.client.host if request.client else "unknown"
    spectator_map_limiter.check(f"{token}:{client_ip}")
    if q_min > q_max or r_min > r_max:
        raise ServiceError(400, "bad_request", "Invalid window bounds")
    return svc.get_map_window(conn, match_id, q_min=q_min, q_max=q_max, r_min=r_min, r_max=r_max)


@router.get("/matches/{match_id}/replay")
def get_replay(match_id: str, conn: psycopg.Connection = Depends(db_conn)) -> dict:
    match_id = parse_match_id(match_id)
    return svc.get_replay(conn, match_id)


@router.get("/matches/{match_id}/bots/{bot_id}/stats")
def get_match_bot_stats(
    match_id: str, bot_id: str, conn: psycopg.Connection = Depends(db_conn)
) -> dict:
    match_id = parse_match_id(match_id)
    return svc.get_match_bot_stats(conn, match_id, bot_id)
