"""Idempotent SQL migration runner."""

from __future__ import annotations

from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _migration_files(directory: Path | None = None) -> list[Path]:
    base = directory or MIGRATIONS_DIR
    return sorted(p for p in base.glob("*.sql") if p.is_file())


def apply_migrations(conn: psycopg.Connection, directory: Path | None = None) -> list[str]:
    """Apply SQL migrations idempotently and return newly applied versions.

    Each file is executed in order. Scripts must be idempotent (safe to re-run).
    Applied versions are recorded in schema_migrations.
    """

    files = _migration_files(directory)
    applied_now: list[str] = []
    with conn.transaction():
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    for path in files:
        version = path.name
        sql = path.read_text(encoding="utf-8")
        with conn.transaction():
            conn.execute(sql)
            cur = conn.execute(
                """
                INSERT INTO schema_migrations (version)
                VALUES (%s)
                ON CONFLICT (version) DO NOTHING
                """,
                (version,),
            )
            if cur.rowcount and cur.rowcount > 0:
                applied_now.append(version)
    return applied_now


def applied_versions(conn: psycopg.Connection) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT version FROM schema_migrations ORDER BY version")
        return [row[0] for row in cur.fetchall()]


def migrate_database_url(database_url: str, directory: Path | None = None) -> list[str]:
    with psycopg.connect(database_url) as conn:
        return apply_migrations(conn, directory=directory)
