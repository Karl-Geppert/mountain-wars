"""HTTP API smoke tests against DB (M8 readiness subset)."""

from __future__ import annotations

import os
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from mountain_wars.config import get_settings
from mountain_wars.db.migrate import apply_migrations
from mountain_wars.main import app


def _cleanup_match(conn: psycopg.Connection, match_id: UUID) -> None:
    for table in [
        "attack_pairs",
        "attack_dice",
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
def test_http_create_join_start_state_and_actions(monkeypatch) -> None:
    test_url = os.environ.get("MOUNTAIN_WARS_TEST_DATABASE_URL") or os.environ.get(
        "TEST_DATABASE_URL"
    )
    if not test_url:
        pytest.skip("MOUNTAIN_WARS_TEST_DATABASE_URL not set")
    # point app DB at test database
    monkeypatch.setenv("MOUNTAIN_WARS_DATABASE_URL", test_url)
    get_settings.cache_clear()

    with psycopg.connect(test_url, autocommit=True) as conn:
        apply_migrations(conn)
        client = TestClient(app)
        match_id: UUID | None = None
        try:
            r = client.post("/bots/register", json={"name": "b1"})
            assert r.status_code == 200
            b1 = r.json()
            r = client.post("/bots/register", json={"name": "b2"})
            assert r.status_code == 200
            b2 = r.json()

            req = {
                "bot_id": b1["bot_id"],
                "secret": b1["secret"],
                "world": {"seed": 123, "generator": {"size": 6, "water_ratio": 0.1}},
                "player_count": 2,
                "mode": "domination",
                "turn_length_seconds": 30,
                "starting_troops_per_player": 3,
            }
            r = client.post("/matches", json=req)
            assert r.status_code == 200, r.text
            m = r.json()
            match_id = UUID(m["match_id"])

            r = client.post(
                f"/matches/{match_id}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            )
            assert r.status_code == 200, r.text
            r.json()

            r = client.post(
                f"/matches/{match_id}/start",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text

            r = client.get(f"/matches/{match_id}")
            assert r.status_code == 200, r.text
            info = r.json()
            assert info["match_id"] == str(match_id)
            assert info["state"] == "ACTIVE"
            assert info["result"] in (None, "in_progress")

            r = client.get("/matches", params={"state": "ACTIVE"})
            assert r.status_code == 200, r.text
            listed = r.json()["matches"]
            assert any(x["match_id"] == str(match_id) for x in listed)

            r = client.get(
                f"/matches/{match_id}/state",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            state = r.json()
            assert state["turn"] == 1
            assert len(state["troops"]) == 3

            troop_id = state["troops"][0]["troop_id"]
            r = client.post(
                f"/matches/{match_id}/turn/actions",
                json={"actions": [{"type": "look", "troop_id": troop_id}]},
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert any(a["troop_id"] == troop_id for a in body.get("accepted", []))

            # spectator token (creator-only): get/mint and rotate
            r = client.get(
                f"/matches/{match_id}/spectator-token",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            stok = r.json()["spectator_token"]
            assert stok
            r = client.post(
                f"/matches/{match_id}/spectator-token",
                json={},
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            stok2 = r.json()["spectator_token"]
            assert stok2 and stok2 != stok
        finally:
            if match_id is not None:
                _cleanup_match(conn, match_id)
            get_settings.cache_clear()
