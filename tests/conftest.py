"""Test configuration and fixtures."""

from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest

try:
    import psycopg
except Exception:  # pragma: no cover - optional in some environments
    psycopg = None  # type: ignore[assignment]


def _test_database_url() -> str | None:
    return os.environ.get("MOUNTAIN_WARS_TEST_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def test_database_url() -> str:
    url = _test_database_url()
    if not url or psycopg is None:
        pytest.skip("test database not configured (set MOUNTAIN_WARS_TEST_DATABASE_URL)")
    return url


@pytest.fixture()
def db_conn(test_database_url: str) -> Iterator[psycopg.Connection]:
    assert psycopg is not None
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        yield conn


@pytest.fixture()
def fresh_match_id() -> UUID:
    return uuid4()

