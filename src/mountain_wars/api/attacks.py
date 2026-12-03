"""Attack endpoints (M5)."""

from __future__ import annotations

from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Header

from mountain_wars.api.deps import db_conn, parse_match_id
from mountain_wars.services import combat as combat_svc
from mountain_wars.services import matches as match_svc
from mountain_wars.services.matches import ServiceError

router = APIRouter(tags=["attacks"])


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    return token


@router.get("/matches/{match_id}/attacks")
def list_attacks(
    match_id: str,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = match_svc.authenticate_match_token(conn, match_id, token)
    # ensure turn state up to date
    match_svc.get_state(conn, match_id, auth)
    with conn.cursor() as cur:
        cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
        row = cur.fetchone()
    turn = int(row[0]) if row and row[0] is not None else 0
    return combat_svc.list_attacks_for_slot(conn, match_id, turn, auth.slot)


@router.get("/matches/{match_id}/attacks/{attack_id}/dice")
def get_attack_dice(
    match_id: str,
    attack_id: str,
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = match_svc.authenticate_match_token(conn, match_id, token)
    return combat_svc.get_dice_state(conn, match_id=match_id, attack_id=attack_id, slot=auth.slot)


@router.put("/matches/{match_id}/attacks/{attack_id}/assignment")
def submit_attack_assignment(
    match_id: str,
    attack_id: str,
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    auth = match_svc.authenticate_match_token(conn, match_id, token)
    pairs = payload.get("pairs") or []
    if not isinstance(pairs, list):
        raise ServiceError(400, "bad_request", "pairs must be a list")
    return combat_svc.submit_assignment(
        conn, match_id=match_id, attack_id=attack_id, slot=auth.slot, pairs=pairs
    )
