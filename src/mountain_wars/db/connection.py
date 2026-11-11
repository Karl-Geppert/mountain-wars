"""Database connection helpers."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from mountain_wars.config import get_settings


def get_database_url() -> str | None:
    settings = get_settings()
    return settings.database_url or os.environ.get("DATABASE_URL")


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    url = get_database_url()
    if not url:
        raise RuntimeError("database_url is not configured")
    with psycopg.connect(url) as conn:
        yield conn
