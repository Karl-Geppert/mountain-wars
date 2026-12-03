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


def _setup_active_match(client: TestClient):
    b1 = client.post("/bots/register", json={"name": "s1"}).json()
    b2 = client.post("/bots/register", json={"name": "s2"}).json()
    req = {
        "bot_id": b1["bot_id"],
        "secret": b1["secret"],
        "world": {"seed": 99, "generator": {"size": 4, "water_ratio": 0.1}},
        "player_count": 2,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": 3,
    }
    m = client.post("/matches", json=req)
    assert m.status_code == 201, m.text
    md = m.json()
    mid = UUID(md["match_id"])
    j2 = client.post(
        f"/matches/{mid}/join", json={"bot_id": b2["bot_id"], "secret": b2["secret"]}
    )
    assert j2.status_code == 200, j2.text
    s = client.post(
        f"/matches/{mid}/start",
        headers={"Authorization": f"Bearer {md['credentials']['match_token']}"},
    )
    assert s.status_code == 200, s.text
    return mid, b1, b2, md


@pytest.mark.db
def test_replay_and_bot_stats_active_and_finished(monkeypatch: pytest.MonkeyPatch) -> None:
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
        mid: UUID | None = None
        try:
            mid, b1, b2, md = _setup_active_match(client)

            # 11.5 replay - publicly readable, ACTIVE
            r = client.get(f"/matches/{mid}/replay")
            assert r.status_code == 200, r.text
            replay = r.json()
            assert replay["match_id"] == str(mid)
            assert replay["state"] == "ACTIVE"
            assert "initial_seed" in replay
            assert "world_definition_ref" in replay
            assert isinstance(replay["turns"], list)
            assert replay["result"] in ("in_progress", "win", "draw")

            # 11.6 per-match bot stats - publicly readable, ACTIVE
            r = client.get(f"/matches/{mid}/bots/{b1['bot_id']}/stats")
            assert r.status_code == 200, r.text
            stats = r.json()
            assert stats["match_id"] == str(mid)
            assert stats["bot_id"] == b1["bot_id"]
            assert "actions_per_turn" in stats
            pcts = stats["time_to_submit_percentiles_ms"]
            assert set(pcts.keys()) >= {"p50", "p95", "p99"}
            assert "timeout_count" in stats
            co = stats["combat_outcomes"]
            assert set(co.keys()) >= {
                "attacks_won",
                "attacks_lost",
                "defenses_won",
                "defenses_lost",
            }
            assert stats["result"] in ("in_progress", "win", "loss", "draw", "cancelled")

            # 11.7 aggregate bot stats - publicly readable
            r = client.get(f"/bots/{b1['bot_id']}/stats")
            assert r.status_code == 200, r.text
            agg = r.json()
            assert agg["bot_id"] == b1["bot_id"]
            assert agg["matches_played"] >= 1
            assert 0.0 <= agg["win_rate"] <= 1.0
            assert isinstance(agg["per_match_trends"], list)
            assert any(t["match_id"] == str(mid) for t in agg["per_match_trends"])

            # Mark match FINISHED to verify ACTIVE+FINISHED availability
            conn.execute(
                """
                UPDATE matches
                SET state='FINISHED', result='draw', winner_slot=NULL
                WHERE match_id=%s
                """,
                (mid,),
            )
            r = client.get(f"/matches/{mid}/replay")
            assert r.status_code == 200
            assert r.json()["state"] == "FINISHED"
            r = client.get(f"/matches/{mid}/bots/{b1['bot_id']}/stats")
            assert r.status_code == 200
            assert r.json()["result"] in ("draw", "loss", "win", "cancelled")
        finally:
            if mid is not None:
                _cleanup_match(conn, mid)
            get_settings.cache_clear()