"""Action endpoints."""

from __future__ import annotations

from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Header

from mountain_wars.api.deps import db_conn, parse_match_id
from mountain_wars.api.rate_limit import action_limiter
from mountain_wars.services import matches as match_svc
from mountain_wars.services import turns as turn_svc
from mountain_wars.services.matches import ServiceError

router = APIRouter(tags=["actions"])


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    return token


@router.post("/matches/{match_id}/turn/actions")
def submit_actions(
    match_id: str,
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(db_conn),
) -> dict:
    match_id = parse_match_id(match_id)
    token = _bearer_token(authorization)
    action_limiter.check(f"{match_id}:{token}")
    auth = match_svc.authenticate_match_token(conn, match_id, token)
    actions = payload.get("actions") or []
    if not isinstance(actions, list):
        raise ServiceError(400, "bad_request", "actions must be a list")
    declare_pass = bool(payload.get("pass", False))
    return turn_svc.submit_actions(
        conn,
        match_id=match_id,
        slot=auth.slot,
        actions=actions,
        declare_pass=declare_pass,
    )
