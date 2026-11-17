"""DB-backed integration test for concurrent match isolation (M3 14.7)."""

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


def _create_req(*, seed: int, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


@pytest.mark.db
def test_two_concurrent_matches_isolated(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    b3 = svc.register_bot(db_conn, name="b3")
    b4 = svc.register_bot(db_conn, name="b4")

    m1 = svc.create_match(
        db_conn,
        request=_create_req(seed=101),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    m2 = svc.create_match(
        db_conn,
        request=_create_req(seed=202),
        creator_bot_id=b3["bot_id"],
        creator_secret=b3["secret"],
    )
    id1, id2 = UUID(m1["match_id"]), UUID(m2["match_id"])
    try:
        j12 = svc.join_match(db_conn, id1, b2["bot_id"], b2["secret"])
        j22 = svc.join_match(db_conn, id2, b4["bot_id"], b4["secret"])
        a11 = svc.authenticate_match_token(db_conn, id1, m1["credentials"]["match_token"])
        a12 = svc.authenticate_match_token(db_conn, id1, j12["credentials"]["match_token"])
        a21 = svc.authenticate_match_token(db_conn, id2, m2["credentials"]["match_token"])
        a22 = svc.authenticate_match_token(db_conn, id2, j22["credentials"]["match_token"])
        svc.start_match(db_conn, id1, a11)
        svc.start_match(db_conn, id2, a21)

        s11 = svc.get_state(db_conn, id1, a11)
        s12 = svc.get_state(db_conn, id1, a12)
        s21 = svc.get_state(db_conn, id2, a21)
        s22 = svc.get_state(db_conn, id2, a22)

        # interleave actions and resolve turns independently
        turn_svc.submit_actions(
            db_conn,
            match_id=id1,
            slot=a11.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s11["troops"]],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=id2,
            slot=a21.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s21["troops"]],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=id2,
            slot=a22.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s22["troops"]],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=id1,
            slot=a12.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s12["troops"]],
            declare_pass=True,
        )

        after11 = svc.get_state(db_conn, id1, a11)
        after21 = svc.get_state(db_conn, id2, a21)
        assert after11["match_id"] == str(id1)
        assert after21["match_id"] == str(id2)
        assert after11["turn"] >= 2
        assert after21["turn"] >= 2

        # isolation: troops and hex state scoped per match
        with db_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM troops WHERE match_id=%s", (id1,))
            c1 = int(cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM troops WHERE match_id=%s", (id2,))
            c2 = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM troops WHERE match_id=%s AND slot NOT IN (1,2)",
                (id1,),
            )
            bad1 = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM hex_state WHERE match_id=%s",
                (id1,),
            )
            h1 = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM hex_state WHERE match_id=%s",
                (id2,),
            )
            h2 = int(cur.fetchone()[0])
        assert c1 == 6
        assert c2 == 6
        assert bad1 == 0
        assert h1 > 0 and h2 > 0
    finally:
        _cleanup_match(db_conn, id1)
        _cleanup_match(db_conn, id2)