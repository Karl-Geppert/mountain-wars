"""DB-backed integration tests for M6 economy/victory basics."""

from __future__ import annotations

from uuid import UUID

import pytest

from mountain_wars.db.migrate import apply_migrations
from mountain_wars.services import matches as svc
from mountain_wars.services import turns as turn_svc


def _cleanup_match(conn, match_id: UUID) -> None:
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