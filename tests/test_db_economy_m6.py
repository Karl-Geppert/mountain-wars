"""DB-backed integration tests for M6 economy/victory basics."""

from __future__ import annotations

from uuid import UUID

import pytest

from mountain_wars.db.migrate import apply_migrations
from mountain_wars.services import matches as svc
from mountain_wars.services import turns as turn_svc


def _cleanup_match(conn, match_id: UUID) -> None:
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


def _create_req(*, seed: int = 77, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


@pytest.mark.db
def test_income_spawns_at_capital(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
        svc.start_match(db_conn, match_id, auth1)

        # give player 1 ownership of 7 hexes total for income (7//3 == 2)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT q, r FROM hex_state
                WHERE match_id=%s AND owner_slot IS NULL
                LIMIT 6
                """,
                (match_id,),
            )
            extra = cur.fetchall()
            for q, r in extra:
                cur.execute(
                    """
                    UPDATE hex_state SET owner_slot=1, troop_count=0, updated_turn=1
                    WHERE match_id=%s AND q=%s AND r=%s
                    """,
                    (match_id, q, r),
                )
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=7 WHERE match_id=%s AND slot=1",
                (match_id,),
            )
            cur.execute(
                "SELECT q, r FROM designated_capitals WHERE match_id=%s AND slot=1",
                (match_id,),
            )
            cap = cur.fetchone()
        assert cap is not None
        cap_hex = (int(cap[0]), int(cap[1]))

        # resolve turn 1 via pass/defend from both
        s1 = svc.get_state(db_conn, match_id, auth1)
        s2 = svc.get_state(db_conn, match_id, auth2)
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"]],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth2.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]],
            declare_pass=True,
        )

        # income spawned 2 troops at p1 capital (turn advanced)
        after = svc.get_state(db_conn, match_id, auth1)
        assert after["turn"] >= 2
        p1_at_cap = [
            t for t in after["troops"]
            if (t["hex"]["q"], t["hex"]["r"]) == cap_hex
        ]
        # started with 3 at capital, plus 2 income spawned
        assert len(p1_at_cap) >= 5
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_respawn_before_elimination(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=78),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
        svc.start_match(db_conn, match_id, auth1)

        # p1 has 0 troops before income but owns 3 hexes -> should respawn 1 and not be eliminated
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET alive=FALSE WHERE match_id=%s AND slot=1",
                (match_id,),
            )
            cur.execute(
                """
                SELECT q, r FROM hex_state
                WHERE match_id=%s AND owner_slot IS NULL
                LIMIT 2
                """,
                (match_id,),
            )
            extra = cur.fetchall()
            for q, r in extra:
                cur.execute(
                    """
                    UPDATE hex_state SET owner_slot=1, troop_count=0, updated_turn=1
                    WHERE match_id=%s AND q=%s AND r=%s
                    """,
                    (match_id, q, r),
                )
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=3 WHERE match_id=%s AND slot=1",
                (match_id,),
            )

        s2 = svc.get_state(db_conn, match_id, auth2)
        # p1 has no alive troops to act, pass; p2 defends/passes
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth2.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]],
            declare_pass=True,
        )

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM troops WHERE match_id=%s AND slot=1 AND alive=TRUE",
                (match_id,),
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT eliminated FROM match_players WHERE match_id=%s AND slot=1",
                (match_id,),
            )
            elim = cur.fetchone()
            cur.execute("SELECT state FROM matches WHERE match_id=%s", (match_id,))
            mstate = cur.fetchone()
        assert row and int(row[0]) >= 1
        assert elim and elim[0] is False
        assert mstate and mstate[0] == "ACTIVE"
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_last_player_standing_wins(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=79),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        svc.start_match(db_conn, match_id, auth1)

        # eliminate p2 by removing troops and giving no income
        with db_conn.cursor() as cur:
            cur.execute("UPDATE troops SET alive=FALSE WHERE match_id=%s AND slot=2", (match_id,))
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=0 WHERE match_id=%s AND slot=2",
                (match_id,),
            )

        s1 = svc.get_state(db_conn, match_id, auth1)
        # p2 has no alive troops (treated as done); submitting p1 actions+pass triggers resolution
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"]],
            declare_pass=True,
        )

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT state, winner_slot, result FROM matches WHERE match_id=%s",
                (match_id,),
            )
            row = cur.fetchone()
        assert row is not None
        assert row[0] == "FINISHED"
        assert int(row[1]) == 1
        assert row[2] == "win"
    finally:
        _cleanup_match(db_conn, match_id)
@pytest.mark.db
def test_simultaneous_elimination_draw(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=80),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        svc.start_match(db_conn, match_id, auth1)

        # both players have no troops and no income -> simultaneous elimination draw
        with db_conn.cursor() as cur:
            cur.execute("UPDATE troops SET alive=FALSE WHERE match_id=%s", (match_id,))
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=0 WHERE match_id=%s AND slot IN (1,2)",
                (match_id,),
            )

        # both players are done (no alive troops); trigger resolution
        turn_svc.resolve_turn_if_ready(db_conn, match_id)

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT state, winner_slot, result FROM matches WHERE match_id=%s",
                (match_id,),
            )
            row = cur.fetchone()
        assert row is not None
        assert row[0] == "FINISHED"
        assert row[1] is None
        assert row[2] == "draw"
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_enemy_occupied_capital_suspends_income(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=81),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
        svc.start_match(db_conn, match_id, auth1)

        s1 = svc.get_state(db_conn, match_id, auth1)
        s2 = svc.get_state(db_conn, match_id, auth2)
        p1_cap = (s1["troops"][0]["hex"]["q"], s1["troops"][0]["hex"]["r"])
        p2_troop = s2["troops"][0]["troop_id"]

        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=6 WHERE match_id=%s AND slot=1",
                (match_id,),
            )
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (p1_cap[0], p1_cap[1], match_id, p2_troop),
            )

        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"]],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth2.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]],
            declare_pass=True,
        )

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM troops WHERE match_id=%s AND slot=1 AND alive=TRUE",
                (match_id,),
            )
            row = cur.fetchone()
        assert row and int(row[0]) == 3
    finally:
        _cleanup_match(db_conn, match_id)
