from uuid import UUID

import pytest

import mountain_wars.services.matches as svc
import mountain_wars.services.turns as turn_svc
from mountain_wars.db.migrate import apply_migrations


def _create_req(seed: int = 91):
    return {
        "world": {"seed": seed, "generator": {"size": 6, "water_ratio": 0.1}},
        "player_count": 2,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": 3,
    }


def _cleanup(db, match_id: UUID) -> None:
    with db.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema='public' AND column_name='match_id'"
        )
        tables = [r[0] for r in cur.fetchall()]
    for t in tables:
        with db.cursor() as cur:
            cur.execute(f'DELETE FROM "{t}" WHERE match_id=%s', (match_id,))
    with db.cursor() as cur:
        cur.execute("DELETE FROM matches WHERE match_id=%s", (match_id,))


def _new_match(db, seed=91):
    apply_migrations(db)
    b1 = svc.register_bot(db, name="b1")
    b2 = svc.register_bot(db, name="b2")
    created = svc.create_match(
        db, request=_create_req(seed), creator_bot_id=b1["bot_id"], creator_secret=b1["secret"]
    )
    mid = UUID(created["match_id"])
    j2 = svc.join_match(db, mid, b2["bot_id"], b2["secret"])
    a1 = svc.authenticate_match_token(db, mid, created["credentials"]["match_token"])
    a2 = svc.authenticate_match_token(db, mid, j2["credentials"]["match_token"])
    svc.start_match(db, mid, a1)
    return mid, a1, a2


@pytest.mark.db
def test_no_progress_stalemate_tiebreaker(db_conn):
    mid, a1, a2 = _new_match(db_conn, seed=91)
    try:
        with db_conn.cursor() as cur:
            cur.execute("UPDATE matches SET no_progress_threshold=2 WHERE match_id=%s", (mid,))
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=10 WHERE match_id=%s AND slot=%s",
                (mid, a1.slot),
            )
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=1 WHERE match_id=%s AND slot=%s",
                (mid, a2.slot),
            )
            cur.execute(
                "SELECT slot,q,r FROM designated_capitals WHERE match_id=%s ORDER BY slot",
                (mid,),
            )
            caps = cur.fetchall()
            for i, (_, q, r) in enumerate(caps):
                cur.execute(
                    """
                    INSERT INTO troops (match_id,troop_id,slot,q,r,alive,spawned_turn)
                    VALUES (%s,%s,99,%s,%s,TRUE,1)
                    """,
                    (mid, f"t_block_{i}", int(q), int(r)),
                )
        for _ in range(5):
            with db_conn.cursor() as cur:
                cur.execute("SELECT state FROM matches WHERE match_id=%s", (mid,))
                if cur.fetchone()[0] != "ACTIVE":
                    break
            turn_svc.submit_actions(
                db_conn, match_id=mid, slot=a1.slot, actions=[], declare_pass=True
            )
            turn_svc.submit_actions(
                db_conn, match_id=mid, slot=a2.slot, actions=[], declare_pass=True
            )
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT state, result, winner_slot, end_reason, no_progress_turns
                FROM matches WHERE match_id=%s
                """,
                (mid,),
            )
            state, result, winner, end_reason, npt = cur.fetchone()
        assert state == "FINISHED"
        assert result == "win"
        assert winner == a1.slot
        assert end_reason == "no_progress_tiebreaker"
        assert npt >= 2
    finally:
        _cleanup(db_conn, mid)


@pytest.mark.db
def test_elimination_credit_recorded(db_conn):
    mid, a1, a2 = _new_match(db_conn, seed=92)
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET alive=FALSE WHERE match_id=%s AND slot=%s",
                (mid, a2.slot),
            )
            cur.execute(
                "SELECT q,r FROM designated_capitals WHERE match_id=%s AND slot=%s",
                (mid, a2.slot),
            )
            q, r = cur.fetchone()
            cur.execute(
                """
                INSERT INTO troops (match_id,troop_id,slot,q,r,alive,spawned_turn)
                VALUES (%s,'t_s1_block',%s,%s,%s,TRUE,1)
                ON CONFLICT DO NOTHING
                """,
                (mid, a1.slot, q, r),
            )
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=0 WHERE match_id=%s AND slot=%s",
                (mid, a2.slot),
            )
        turn_svc.submit_actions(db_conn, match_id=mid, slot=a1.slot, actions=[], declare_pass=True)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT eliminated, eliminated_by_slot
                FROM match_players WHERE match_id=%s AND slot=%s
                """,
                (mid, a2.slot),
            )
            elim, by = cur.fetchone()
        assert bool(elim) is True
        assert by == a1.slot
    finally:
        _cleanup(db_conn, mid)