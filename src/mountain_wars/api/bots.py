"""Bot endpoints."""

from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends

from mountain_wars.api.deps import db_conn
from mountain_wars.services.matches import register_bot

router = APIRouter(tags=["bots"])


@router.post("/bots/register")
def register(name: str | None = None, conn: psycopg.Connection = Depends(db_conn)) -> dict:
    # accept empty body or simple; keep minimal
    return register_bot(conn, name=name)
