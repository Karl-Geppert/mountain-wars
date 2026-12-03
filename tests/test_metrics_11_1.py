from __future__ import annotations

import os
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from mountain_wars.config import get_settings
from mountain_wars.db.migrate import apply_migrations
from mountain_wars.main import app
from mountain_wars.services import turns as turn_svc


def _cleanup_match(conn: psycopg.Connection, match_id: UUID) -> None:
    for table in [
        "combat_steps",
        "combat_contests",
        "attack_troops",
        "attacks",
        "turn_actions",
        "intents",
        "turn_deltas",
        "troops",
        "entrenchment_tenure",
        "designated_capitals",
        "owned_hex_counters",
        "hex_state",
        "match_hex_terrain",
        "match_players",
        "worlds",
        "matches",
    ]:
        conn.execute(f"DELETE FROM {table} WHERE match_id = %s", (match_id,))


@pytest.mark.db
def test_metrics_record_resolved_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    test_url = os.environ.get("MOUNTAIN_WARS_TEST_DATABASE_URL") or os.environ.get(
        "TEST_DATABASE_URL"
    )
    if not test_url:
        pytest.skip("MOUNTAIN_WARS_TEST_DATABASE_URL not set")
    monkeypatch.setenv("MOUNTAIN_WARS_DATABASE_URL", test_url)
    get_settings.cache_clear()

    with psycopg.connect(test_url, autocommit=True) as conn:
        apply_migrations(conn)
        client = TestClient(app)
        match_id: UUID | None = None
        try:
            b1 = client.post("/bots/register", json={"name": "m1"}).json()
            b2 = client.post("/bots/register", json={"name": "m2"}).json()
            m = client.post(
                "/matches",
                json={
                    "bot_id": b1["bot_id"],
                    "secret": b1["secret"],
                    "world": {"seed": 7, "generator": {"size": 4, "water_ratio": 0.1}},
                    "player_count": 2,
                    "mode": "domination",
                    "turn_length_seconds": 30,
                    "starting_troops_per_player": 3,
                },
            )
            assert m.status_code == 201
            md = m.json()
            match_id = UUID(md["match_id"])
            j2 = client.post(
                f"/matches/{match_id}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            ).json()
            client.post(
                f"/matches/{match_id}/start",
                headers={"Authorization": f"Bearer {md['credentials']['match_token']}"},
            )

            # submit actions for both players so turn can resolve cleanly
            for tok in [md["credentials"]["match_token"], j2["credentials"]["match_token"]]:
                st = client.get(
                    f"/matches/{match_id}/state", headers={"Authorization": f"Bearer {tok}"}
                ).json()
                actions = [
                    {"type": "defend", "troop_id": t["troop_id"]}
                    for t in st.get("troops", [])
                ]
                client.post(
                    f"/matches/{match_id}/turn/actions",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"actions": actions, "pass": True},
                )

            # force window expiry and resolve
            conn.execute(
                "UPDATE matches SET window_ends_at = NOW() - INTERVAL '1 second' WHERE match_id=%s",
                (match_id,),
            )
            resolved = turn_svc.resolve_turn_if_ready(conn, match_id, force_deadline=True)
            assert resolved is True

            resp = client.get("/metrics")
            assert resp.status_code == 200
            body = resp.text
            assert "mountain_wars_turn_duration_seconds" in body
            assert "mountain_wars_actions_submitted_total" in body
        finally:
            if match_id is not None:
                _cleanup_match(conn, match_id)
            get_settings.cache_clear()