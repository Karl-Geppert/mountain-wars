"""HTTP API smoke tests against DB (M8 readiness subset)."""

from __future__ import annotations

import os
import time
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
            assert r.status_code == 201
            b1 = r.json()
            r = client.post("/bots/register", json={"name": "b2"})
            assert r.status_code == 201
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
            assert r.status_code == 201, r.text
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


@pytest.mark.db
def test_http_attack_dice_and_assignment_endpoints(monkeypatch) -> None:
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
            b1 = client.post("/bots/register", json={"name": "b1"}).json()
            b2 = client.post("/bots/register", json={"name": "b2"}).json()
            req = {
                "bot_id": b1["bot_id"],
                "secret": b1["secret"],
                "world": {"seed": 321, "generator": {"size": 6, "water_ratio": 0.1}},
                "player_count": 2,
                "mode": "domination",
                "turn_length_seconds": 30,
                "starting_troops_per_player": 3,
            }
            m = client.post("/matches", json=req).json()
            match_id = UUID(m["match_id"])
            j2 = client.post(
                f"/matches/{match_id}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            ).json()
            client.post(
                f"/matches/{match_id}/start",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )

            # inject a pending occupied contest+step for slot 1 (creator) to exercise endpoints
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO combat_contests (
                        match_id, turn_number, contest_id, kind, target_q, target_r
                    ) VALUES (%s,1,'cst_http','occupied',0,0)
                    """,
                    (match_id,),
                )
                cur.execute(
                    """
                    INSERT INTO attacks (
                        match_id, turn_number, attack_id, attacker_slot, defender_slot,
                        target_q, target_r, kind, status, contest_id
                    ) VALUES (%s,1,'atk_http',1,2,0,0,'occupied','awaiting_assignment','cst_http')
                    """,
                    (match_id,),
                )
                cur.execute(
                    """
                    INSERT INTO combat_steps (
                        match_id, contest_id, step_index, kind, side_a_slot, side_b_slot,
                        requires_b_assignment, dice_a, dice_b, committed_a, committed_b
                    ) VALUES (%s,'cst_http',0,'occupied',1,2,FALSE,'[6]'::jsonb,'[4]'::jsonb,1,1)
                    """,
                    (match_id,),
                )

            r = client.get(
                f"/matches/{match_id}/attacks",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            attacks = r.json().get("attacks", [])
            listed = [a for a in attacks if a["attack_id"] == "atk_http"]
            assert listed
            assert listed[0]["contest_id"] == "cst_http"
            assert listed[0]["step_index"] == 0
            assert listed[0]["step_status"] == "awaiting_assignment"

            r = client.get(
                f"/matches/{match_id}/attacks/atk_http/dice",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            dice = r.json()
            assert dice["contest_id"] == "cst_http"
            assert dice["step_index"] == 0
            assert dice["attacker_dice"][0]["index"] == 0
            assert dice["defender_dice"][0]["index"] == 0

            # occupied steps are attacker-side only: defender's credential gets 403
            r = client.get(
                f"/matches/{match_id}/attacks/atk_http/dice",
                headers={"Authorization": f"Bearer {j2['credentials']['match_token']}"},
            )
            assert r.status_code == 403

            r = client.put(
                f"/matches/{match_id}/attacks/atk_http/assignment",
                json={"pairs": [{"attacker_index": 0, "defender_index": 0}]},
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["status"] == "assigned"
        finally:
            if match_id is not None:
                _cleanup_match(conn, match_id)
            get_settings.cache_clear()


@pytest.mark.db
def test_http_state_slices_enemy_positions_outside_visibility(monkeypatch) -> None:
    """7.2: state carries own troops + visible hexes only; enemies outside
    visibility are absent, and visible enemies report a count without ids."""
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
            b1 = client.post("/bots/register", json={"name": "fog1"}).json()
            b2 = client.post("/bots/register", json={"name": "fog2"}).json()
            m = client.post(
                "/matches",
                json={
                    "bot_id": b1["bot_id"],
                    "secret": b1["secret"],
                    "world": {"seed": 333, "generator": {"size": 6, "water_ratio": 0.1}},
                    "player_count": 2,
                    "mode": "domination",
                    "turn_length_seconds": 30,
                    "starting_troops_per_player": 3,
                },
            ).json()
            match_id = UUID(m["match_id"])
            client.post(
                f"/matches/{match_id}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            )
            client.post(
                f"/matches/{match_id}/start",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            h1 = {"Authorization": f"Bearer {m['credentials']['match_token']}"}

            # stage: p2 t1 far away (invisible), t2/t3 adjacent to p1's capital
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT q, r FROM designated_capitals WHERE match_id=%s AND slot=1",
                    (match_id,),
                )
                cap_row = cur.fetchone()
                assert cap_row is not None
                cq, cr = int(cap_row[0]), int(cap_row[1])
                cur.execute(
                    """
                    SELECT q, r FROM match_hex_terrain
                    WHERE match_id=%s
                      AND (abs(q-%s)+abs(r-%s)+abs((q+r)-(%s+%s)))/2 >= 3
                    LIMIT 1
                    """,
                    (match_id, cq, cr, cq, cr),
                )
                far_row = cur.fetchone()
                assert far_row is not None
                fq, fr = int(far_row[0]), int(far_row[1])
                cur.execute(
                    """
                    SELECT q, r FROM match_hex_terrain
                    WHERE match_id=%s
                      AND (abs(q-%s)+abs(r-%s)+abs((q+r)-(%s+%s)))/2 = 1
                      AND (terrain IN ('land','city') OR (terrain='water' AND is_ford))
                    LIMIT 1
                    """,
                    (match_id, cq, cr, cq, cr),
                )
                adj_row = cur.fetchone()
                assert adj_row is not None
                aq, ar = int(adj_row[0]), int(adj_row[1])
                for tid in ("t_s2_1", "t_s2_2", "t_s2_3"):
                    dest = (fq, fr) if tid == "t_s2_1" else (aq, ar)
                    cur.execute(
                        "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                        (dest[0], dest[1], match_id, tid),
                    )

            st = client.get(f"/matches/{match_id}/state", headers=h1).json()
            vis = {(h["hex"]["q"], h["hex"]["r"]) for h in st["visible_hexes"]}

            # own troops sliced by slot, with troop_ids
            assert {t["troop_id"] for t in st["troops"]} == {
                "t_s1_1",
                "t_s1_2",
                "t_s1_3",
            }
            # far enemy position absent entirely
            assert (fq, fr) not in vis
            # adjacent enemy present as a count, without troop_ids
            assert (aq, ar) in vis
            occ = next(
                h
                for h in st["visible_hexes"]
                if (h["hex"]["q"], h["hex"]["r"]) == (aq, ar)
            )
            p2_occ = [o for o in occ["occupants"] if o["player_id"] == "p_2"]
            assert p2_occ and p2_occ[0]["count"] == 2
            assert "troop_ids" not in p2_occ[0]
            # no visible hex discloses enemy troop_ids anywhere
            for h in st["visible_hexes"]:
                for o in h["occupants"]:
                    if o["player_id"] != "p_1":
                        assert "troop_ids" not in o
        finally:
            if match_id is not None:
                _cleanup_match(conn, match_id)
            get_settings.cache_clear()


def test_token_bucket_limiter_defaults_burst_and_refill() -> None:
    """4.2 unit: 10 req/s sustained, burst 20 defaults; deterministic refill."""
    from mountain_wars.api.rate_limit import TokenBucketLimiter
    from mountain_wars.services.matches import ServiceError

    limiter = TokenBucketLimiter()
    assert limiter.rate == 10.0 and limiter.burst == 20.0

    scoped = TokenBucketLimiter(rate_per_sec=10.0, burst=2)
    scoped.check("k")
    scoped.check("k")  # burst consumed
    with pytest.raises(ServiceError) as exc:
        scoped.check("k")
    assert exc.value.code == "rate_limit"
    # separate credential has its own bucket
    scoped.check("other")
    # replenishment: 0.25s at 10/s refills >= 2 tokens
    time.sleep(0.25)
    scoped.check("k")
    scoped.check("k")


@pytest.mark.db
def test_http_cross_player_and_cross_match_rejected(monkeypatch) -> None:
    """8.2: player-A bots cannot act on player-B troops; cross-match tokens are rejected."""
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
        ids: list[UUID] = []
        try:
            b1 = client.post("/bots/register", json={"name": "autha"}).json()
            b2 = client.post("/bots/register", json={"name": "authb"}).json()
            world = {"seed": 334, "generator": {"size": 6, "water_ratio": 0.1}}
            m1 = client.post(
                "/matches",
                json={
                    "bot_id": b1["bot_id"],
                    "secret": b1["secret"],
                    "world": world,
                    "player_count": 2,
                    "mode": "domination",
                    "turn_length_seconds": 30,
                    "starting_troops_per_player": 3,
                },
            ).json()
            m2 = client.post(
                "/matches",
                json={
                    "bot_id": b2["bot_id"],
                    "secret": b2["secret"],
                    "world": world,
                    "player_count": 2,
                    "mode": "domination",
                    "turn_length_seconds": 30,
                    "starting_troops_per_player": 3,
                },
            ).json()
            ids = [UUID(m1["match_id"]), UUID(m2["match_id"])]
            # m1: creator b1 + joiner b2; m2: creator b2 + joiner b1
            client.post(
                f"/matches/{ids[0]}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            )
            client.post(
                f"/matches/{ids[1]}/join",
                json={"bot_id": b1["bot_id"], "secret": b1["secret"]},
            )
            client.post(
                f"/matches/{ids[0]}/start",
                headers={"Authorization": f"Bearer {m1['credentials']['match_token']}"},
            )
            client.post(
                f"/matches/{ids[1]}/start",
                headers={"Authorization": f"Bearer {m2['credentials']['match_token']}"},
            )
            h1_m1 = {"Authorization": f"Bearer {m1['credentials']['match_token']}"}
            h1_m2 = {"Authorization": f"Bearer {m2['credentials']['match_token']}"}

            # player A's credential cannot act on player B's troop
            r = client.post(
                f"/matches/{ids[0]}/turn/actions",
                json={"actions": [{"type": "defend", "troop_id": "t_s2_1"}]},
                headers=h1_m1,
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["accepted"] == []
            assert body["rejected"] and body["rejected"][0]["code"] == "invalid_action"
            # nothing was persisted for the enemy troop
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM turn_actions
                    WHERE match_id=%s AND troop_id='t_s2_1' AND turn_number=1
                    """,
                    (ids[0],),
                )
                row = cur.fetchone()
                assert row is not None
                assert int(row[0]) == 0

            # match 1's token is rejected on match 2 (per-match credentials)
            r = client.post(
                f"/matches/{ids[1]}/turn/actions",
                json={"actions": []},
                headers=h1_m1,
            )
            assert r.status_code == 403, r.text
            assert r.json()["error"]["code"] == "cross_match_credential"
            # sanity: match 2's own token works there
            r = client.post(
                f"/matches/{ids[1]}/turn/actions",
                json={"actions": []},
                headers=h1_m2,
            )
            assert r.status_code == 200, r.text
        finally:
            for mid in ids:
                _cleanup_match(conn, mid)
            get_settings.cache_clear()


@pytest.mark.db
def test_http_rate_limit_429_on_burst_exceeded(monkeypatch) -> None:
    """4.2: bot turn-interaction endpoints enforce the per-credential token bucket.

    Replenishment is pinned to zero so the burst boundary is deterministic
    regardless of request latency (the 10 req/s default itself is covered by the
    limiter unit test above)."""
    test_url = os.environ.get("MOUNTAIN_WARS_TEST_DATABASE_URL") or os.environ.get(
        "TEST_DATABASE_URL"
    )
    if not test_url:
        pytest.skip("MOUNTAIN_WARS_TEST_DATABASE_URL not set")
    monkeypatch.setenv("MOUNTAIN_WARS_DATABASE_URL", test_url)
    from mountain_wars.api.rate_limit import action_limiter

    monkeypatch.setattr(action_limiter, "rate", 0.0)
    get_settings.cache_clear()

    with psycopg.connect(test_url, autocommit=True) as conn:
        apply_migrations(conn)
        client = TestClient(app)
        match_id: UUID | None = None
        try:
            b1 = client.post("/bots/register", json={"name": "rl1"}).json()
            b2 = client.post("/bots/register", json={"name": "rl2"}).json()
            m = client.post(
                "/matches",
                json={
                    "bot_id": b1["bot_id"],
                    "secret": b1["secret"],
                    "world": {"seed": 322, "generator": {"size": 6, "water_ratio": 0.1}},
                    "player_count": 2,
                    "mode": "domination",
                    "turn_length_seconds": 30,
                    "starting_troops_per_player": 3,
                },
            ).json()
            match_id = UUID(m["match_id"])
            j2 = client.post(
                f"/matches/{match_id}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            ).json()
            assert "credentials" in j2
            client.post(
                f"/matches/{match_id}/start",
                headers={"Authorization": f"Bearer {m['credentials']['match_token']}"},
            )
            headers = {"Authorization": f"Bearer {m['credentials']['match_token']}"}

            # with replenishment pinned to zero: 20-request burst passes, 21st is limited
            statuses = []
            for _ in range(21):
                r = client.post(
                    f"/matches/{match_id}/turn/actions",
                    json={"actions": []},
                    headers=headers,
                )
                statuses.append(r.status_code)
            assert statuses[:20] == [200] * 20
            assert statuses[20] == 429, statuses
            assert r.json()["error"]["code"] == "rate_limit"

            # a different credential has its own bucket (per-credential limiting)
            r = client.post(
                f"/matches/{match_id}/turn/actions",
                json={"actions": []},
                headers={"Authorization": f"Bearer {j2['credentials']['match_token']}"},
            )
            assert r.status_code != 429
        finally:
            if match_id is not None:
                _cleanup_match(conn, match_id)
            get_settings.cache_clear()
