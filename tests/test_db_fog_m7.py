"""DB-backed integration tests for M7 fog of war (7.1 adjacency forget-on-loss,
7.3 look-based distance-2 scouting)."""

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


def _create_req(*, seed: int = 91, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


def _new_match(db_conn, *, seed: int):
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=seed),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
    auth1 = svc.authenticate_match_token(
        db_conn, match_id, created["credentials"]["match_token"]
    )
    auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
    svc.start_match(db_conn, match_id, auth1)
    return match_id, auth1, auth2


def _visible_hexes(state: dict) -> set[tuple[int, int]]:
    return {(int(h["hex"]["q"]), int(h["hex"]["r"])) for h in state["visible_hexes"]}


def _hex_at_distance(
    db_conn, match_id: UUID, center: tuple[int, int], dist: int
) -> tuple[int, int] | None:
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT q, r FROM match_hex_terrain
            WHERE match_id=%s
              AND (abs(q-%s)+abs(r-%s)+abs((q+r)-(%s+%s)))/2 = %s
            LIMIT 1
            """,
            (match_id, center[0], center[1], center[0], center[1], dist),
        )
        row = cur.fetchone()
    return None if row is None else (int(row[0]), int(row[1]))


# ---------------------------------------------------------------------------
# 7.1: adjacency visibility with forget-on-loss
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_adjacent_visibility_forgotten_when_troop_leaves(db_conn) -> None:
    match_id, auth1, auth2 = _new_match(db_conn, seed=91)
    try:
        s1 = svc.get_state(db_conn, match_id, auth1)
        cap = (s1["troops"][0]["hex"]["q"], s1["troops"][0]["hex"]["r"])

        # stage: a passable hex adjacent to the capital, plus the hex one step
        # beyond it (distance 2 from the capital, adjacent to the staging hex)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.q, a.r, x.q, x.r
                FROM match_hex_terrain a
                JOIN match_hex_terrain x
                  ON x.match_id = a.match_id
                 AND (x.q, x.r) IN (
                   VALUES (a.q, a.r+1), (a.q, a.r-1), (a.q+1, a.r),
                          (a.q-1, a.r), (a.q+1, a.r-1), (a.q-1, a.r+1))
                WHERE a.match_id = %s
                  AND (abs(a.q-%s)+abs(a.r-%s)+abs((a.q+a.r)-(%s+%s)))/2 = 1
                  AND (abs(x.q-%s)+abs(x.r-%s)+abs((x.q+x.r)-(%s+%s)))/2 = 2
                  AND (a.terrain IN ('land','city') OR (a.terrain='water' AND a.is_ford))
                LIMIT 1
                """,
                (
                    match_id,
                    cap[0], cap[1], cap[0], cap[1],
                    cap[0], cap[1], cap[0], cap[1],
                ),
            )
            row = cur.fetchone()
        assert row is not None, "expected a staging hex with an outer neighbor"
        stage = (int(row[0]), int(row[1]))
        beyond = (int(row[2]), int(row[3]))

        # before moving: adjacency ring visible, the outer hex not
        vis = _visible_hexes(svc.get_state(db_conn, match_id, auth1))
        assert cap in vis and stage in vis
        assert beyond not in vis

        # turn 1: t_s1_1 advances -> the outer hex becomes visible
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {"type": "move", "troop_id": "t_s1_1", "to": {"q": stage[0], "r": stage[1]}},
                {"type": "defend", "troop_id": "t_s1_2"},
                {"type": "defend", "troop_id": "t_s1_3"},
            ],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        vis = _visible_hexes(svc.get_state(db_conn, match_id, auth1))
        assert beyond in vis

        # turn 2: t_s1_1 returns; the outer hex is forgotten (no adjacent troop)
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {"type": "move", "troop_id": "t_s1_1", "to": {"q": cap[0], "r": cap[1]}},
                {"type": "defend", "troop_id": "t_s1_2"},
                {"type": "defend", "troop_id": "t_s1_3"},
            ],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        vis = _visible_hexes(svc.get_state(db_conn, match_id, auth1))
        assert beyond not in vis
        assert stage in vis  # still adjacent via the capital garrison
    finally:
        _cleanup_match(db_conn, match_id)


# ---------------------------------------------------------------------------
# 7.3: look-based scouting (distance 2, remainder of the turn only)
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_look_scouts_distance_two_for_remainder_of_turn(db_conn) -> None:
    match_id, auth1, auth2 = _new_match(db_conn, seed=92)
    try:
        s1 = svc.get_state(db_conn, match_id, auth1)
        cap = (s1["troops"][0]["hex"]["q"], s1["troops"][0]["hex"]["r"])
        d2 = _hex_at_distance(db_conn, match_id, cap, 2)
        d3 = _hex_at_distance(db_conn, match_id, cap, 3)
        assert d2 is not None and d3 is not None

        # pre-look: nothing at distance >= 2 is visible
        vis = _visible_hexes(s1)
        assert d2 not in vis and d3 not in vis

        # p1 scouts with t_s1_1 (and passes): distance-2 visible for this turn
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "look", "troop_id": "t_s1_1"}],
            declare_pass=True,
        )
        vis = _visible_hexes(svc.get_state(db_conn, match_id, auth1))
        assert d2 in vis
        assert d3 not in vis  # scouting reaches distance 2, not 3

        # next turn: scout vision reverts to the adjacency rule
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2
        vis = _visible_hexes(svc.get_state(db_conn, match_id, auth1))
        assert d2 not in vis
        assert cap in vis
    finally:
        _cleanup_match(db_conn, match_id)
