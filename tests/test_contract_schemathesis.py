"""Schemathesis contract tests against the published OpenAPI document (task 8.1)."""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
import schemathesis
from hypothesis import HealthCheck, settings

from mountain_wars.config import get_settings
from mountain_wars.db.migrate import apply_migrations
from mountain_wars.main import app

OPENAPI_PATH = (
    Path(__file__).resolve().parents[1]
    / "openspec"
    / "changes"
    / "core-game-loop"
    / "openapi.yaml"
)
schema = schemathesis.openapi.from_path(str(OPENAPI_PATH))
try:
    schema.config.checks.unsupported_method.enabled = False
except Exception:
    pass


@pytest.mark.db
@settings(
    max_examples=3,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@schema.parametrize()
def test_openapi_contract(case: schemathesis.Case, monkeypatch: pytest.MonkeyPatch) -> None:
    test_url = os.environ.get("MOUNTAIN_WARS_TEST_DATABASE_URL") or os.environ.get(
        "TEST_DATABASE_URL"
    )
    if not test_url:
        pytest.skip("MOUNTAIN_WARS_TEST_DATABASE_URL not set")
    monkeypatch.setenv("MOUNTAIN_WARS_DATABASE_URL", test_url)
    get_settings.cache_clear()
    with psycopg.connect(test_url, autocommit=True) as conn:
        apply_migrations(conn)
    try:
        checks = [
            c
            for c in schemathesis.checks.CHECKS.get_all()
            if "unsupported" not in getattr(c, "__name__", "").lower()
            and "allow" not in getattr(c, "__name__", "").lower()
        ]
        case.call_and_validate(
            app=app,
            base_url="http://testserver",
            checks=checks,  # type: ignore[arg-type]  # schemathesis stubs narrower than runtime
        )
    finally:
        get_settings.cache_clear()
