"""DB-backed integration tests for M4 basics (actions, visibility)."""

from __future__ import annotations

from uuid import UUID

import pytest

from mountain_wars.db.migrate import apply_migrations
from mountain_wars.services import combat as combat_svc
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


def _create_req(*, seed: int = 42, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


@pytest.mark.db
def test_action_intake_ownership_and_visibility(db_conn) -> None:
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

        state1 = svc.get_state(db_conn, match_id, auth1)
        assert state1["turn"] == 1
        assert state1["last_turn_seed"] is None
        assert len(state1["troops"]) == 3
        own_hexes = {(t["hex"]["q"], t["hex"]["r"]) for t in state1["troops"]}
        assert len(own_hexes) == 1
        cap = next(iter(own_hexes))
        vis_by_hex = {(h["hex"]["q"], h["hex"]["r"]): h for h in state1["visible_hexes"]}
        assert cap in vis_by_hex
        occ = vis_by_hex[cap]["occupants"]
        assert any(o["player_id"] == "p_1" and o["count"] == 3 and "troop_ids" in o for o in occ)

        troop1 = state1["troops"][0]["troop_id"]
        troop2_other = svc.get_state(db_conn, match_id, auth2)["troops"][0]["troop_id"]

        # ownership enforced: cannot act on other player's troop
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "look", "troop_id": troop2_other}],
        )
        assert res["rejected"] and res["rejected"][0]["code"] == "invalid_action"

        # valid look accepted and extends visibility in same turn state fetch
        before = len(state1["visible_hexes"])
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "look", "troop_id": troop1}],
        )
        assert any(a["troop_id"] == troop1 and a["type"] == "look" for a in res["accepted"])
        after_state = svc.get_state(db_conn, match_id, auth1)
        assert len(after_state["visible_hexes"]) >= before

        # troop already acted
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "defend", "troop_id": troop1}],
        )
        assert res["rejected"] and res["rejected"][0]["code"] == "troop_already_acted"
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_move_resolves_and_visibility_forgets(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=42),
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

        state1 = svc.get_state(db_conn, match_id, auth1)
        troop = state1["troops"][0]
        troop_id = troop["troop_id"]
        origin = (troop["hex"]["q"], troop["hex"]["r"])
        # find adjacent passable land/city/ford hex not occupied at start (empty)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT n.q, n.r
                FROM (
                  VALUES
                    (%s,%s+1),(%s,%s-1),(%s+1,%s),(%s-1,%s),(%s+1,%s-1),(%s-1,%s+1)
                ) AS n(q,r)
                JOIN match_hex_terrain t ON t.match_id=%s AND t.q=n.q AND t.r=n.r
                LEFT JOIN troops tr
                  ON tr.match_id=t.match_id AND tr.q=t.q AND tr.r=t.r AND tr.alive=TRUE
                WHERE (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
                  AND tr.troop_id IS NULL
                LIMIT 1
                """,
                (
                    origin[0],
                    origin[1],
                    origin[0],
                    origin[1],
                    origin[0],
                    origin[1],
                    origin[0],
                    origin[1],
                    origin[0],
                    origin[1],
                    origin[0],
                    origin[1],
                    match_id,
                ),
            )
            row = cur.fetchone()
        assert row is not None, "expected a passable adjacent empty hex"
        dest = (int(row[0]), int(row[1]))

        # move one troop; others defend; both players pass to trigger early resolve
        actions1 = [{"type": "move", "troop_id": troop_id, "to": {"q": dest[0], "r": dest[1]}}]
        for t in state1["troops"][1:]:
            actions1.append({"type": "defend", "troop_id": t["troop_id"]})
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1, declare_pass=True
        )
        state2 = svc.get_state(db_conn, match_id, auth2)
        actions2 = [{"type": "defend", "troop_id": t["troop_id"]} for t in state2["troops"]]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=actions2, declare_pass=True
        )

        # turn should advance (early resolve) and moved troop should be at dest
        state1_after = svc.get_state(db_conn, match_id, auth1)
        assert state1_after["turn"] >= 2
        assert state1_after["last_turn_seed"] is not None
        by_id = {t["troop_id"]: t for t in state1_after["troops"]}
        assert (by_id[troop_id]["hex"]["q"], by_id[troop_id]["hex"]["r"]) == dest

        # visibility recomputed from current positions (implies forget-on-loss): every visible hex
        # is within adjacency (distance <= 1) of some own troop in this state snapshot.
        visible_hexes = {(h["hex"]["q"], h["hex"]["r"]) for h in state1_after["visible_hexes"]}
        troop_hexes = {(t["hex"]["q"], t["hex"]["r"]) for t in state1_after["troops"]}
        assert dest in visible_hexes
        for vq, vr in visible_hexes:
            assert any(
                max(abs(vq - tq), abs(vr - tr), abs((vq + vr) - (tq + tr))) <= 1
                for (tq, tr) in troop_hexes
            )
    finally:
        _cleanup_match(db_conn, match_id)


# ---------------------------------------------------------------------------
# Helpers for the M4 breadth tests below
# ---------------------------------------------------------------------------


def _adjacent_passable(db_conn, target: tuple[int, int], match_id: UUID, exclude=None):
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT n.q, n.r
            FROM (
              VALUES (%s,%s+1),(%s,%s-1),(%s+1,%s),(%s-1,%s),(%s+1,%s-1),(%s-1,%s+1)
            ) AS n(q,r)
            JOIN match_hex_terrain t ON t.match_id=%s AND t.q=n.q AND t.r=n.r
            WHERE (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
              AND NOT (n.q=%s AND n.r=%s)
            """,
            (
                target[0], target[1], target[0], target[1], target[0], target[1],
                target[0], target[1], target[0], target[1], target[0], target[1],
                match_id, target[0], target[1],
            ),
        )
        rows = [(int(r[0]), int(r[1])) for r in cur.fetchall()]
    if exclude is not None:
        rows = [p for p in rows if p not in exclude]
    return rows


def _state_hex(state: dict, troop_id: str) -> tuple[int, int] | None:
    for t in state["troops"]:
        if t["troop_id"] == troop_id:
            return (int(t["hex"]["q"]), int(t["hex"]["r"]))
    return None


def _force_deadline(db_conn, match_id: UUID) -> None:
    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE matches SET window_ends_at = NOW() - INTERVAL '1 second' "
            "WHERE match_id = %s",
            (match_id,),
        )


# ---------------------------------------------------------------------------
# 4.1 / 4.5: lifecycle, deadline resolution, pass and AFK defaults
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_all_pass_with_no_actions_resolves_immediately(db_conn) -> None:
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

        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        # first pass alone: window stays open
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 1
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        # explicit all-pass ends the window early
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_deadline_resolves_with_afk_defaults(db_conn) -> None:
    """4.1/4.5: at deadline an AFK player defaults to hold; unassigned attacks repel."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=43),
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
        attacker = s1["troops"][0]
        defender_hex = (s2["troops"][0]["hex"]["q"], s2["troops"][0]["hex"]["r"])
        adjs = _adjacent_passable(db_conn, defender_hex, match_id)
        assert adjs
        adj = adjs[0]
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (adj[0], adj[1], match_id, attacker["troop_id"]),
            )

        # p1 acts and passes; p2 is AFK (never submits)
        actions1 = [
            {
                "type": "move",
                "troop_id": attacker["troop_id"],
                "to": {"q": defender_hex[0], "r": defender_hex[1]},
            }
        ] + [{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"][1:]]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1, declare_pass=True
        )
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 1  # window still open (deadline not due)

        _force_deadline(db_conn, match_id)
        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is True
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2

        # unassigned attack repelled at deadline: attacker back at origin
        after1 = svc.get_state(db_conn, match_id, auth1)
        assert _state_hex(after1, attacker["troop_id"]) == adj
        # AFK player's troops held position (defaulted defend intents)
        after2 = svc.get_state(db_conn, match_id, auth2)
        for t in s2["troops"]:
            expected = (t["hex"]["q"], t["hex"]["r"])
            assert _state_hex(after2, t["troop_id"]) == expected
    finally:
        _cleanup_match(db_conn, match_id)


# ---------------------------------------------------------------------------
# 4.3: validation breadth and move/merge/attack classification
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_move_validation_rejects_invalid_targets(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=44),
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

        s1 = svc.get_state(db_conn, match_id, auth1)
        troop = s1["troops"][0]
        origin = (troop["hex"]["q"], troop["hex"]["r"])

        # non-adjacent destination
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {
                    "type": "move",
                    "troop_id": troop["troop_id"],
                    "to": {"q": origin[0] + 2, "r": origin[1]},
                }
            ],
        )
        assert res["rejected"] and res["rejected"][0]["code"] == "invalid_action"

        # impassable (water, non-ford) adjacent destination
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT w.q, w.r, n.q, n.r
                FROM match_hex_terrain w
                JOIN match_hex_terrain n
                  ON n.match_id=w.match_id
                 AND (n.q,n.r) IN (
                   VALUES (w.q,w.r+1),(w.q,w.r-1),(w.q+1,w.r),
                          (w.q-1,w.r),(w.q+1,w.r-1),(w.q-1,w.r+1))
                LEFT JOIN troops tr
                  ON tr.match_id=w.match_id AND tr.q=n.q AND tr.r=n.r AND tr.alive=TRUE
                WHERE w.match_id=%s AND w.terrain='water' AND NOT w.is_ford
                  AND (n.terrain IN ('land','city') OR (n.terrain='water' AND n.is_ford))
                  AND tr.troop_id IS NULL
                LIMIT 1
                """,
                (match_id,),
            )
            row = cur.fetchone()
        if row is None:
            return  # map has no water-adjacent pair; adjacency rejection already verified
        water = (int(row[0]), int(row[1]))
        staging = (int(row[2]), int(row[3]))
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (staging[0], staging[1], match_id, troop["troop_id"]),
            )
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {
                    "type": "move",
                    "troop_id": troop["troop_id"],
                    "to": {"q": water[0], "r": water[1]},
                }
            ],
        )
        assert res["rejected"] and res["rejected"][0]["code"] == "invalid_action"
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_friendly_converging_merge_applies(db_conn) -> None:
    """4.3: same-slot troops converging on an empty hex merge at resolution."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=45),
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
        origin = (s1["troops"][0]["hex"]["q"], s1["troops"][0]["hex"]["r"])
        adjs = _adjacent_passable(db_conn, origin, match_id, exclude={origin})
        target = None
        for cand in adjs:
            with db_conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM troops WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE",
                    (match_id, cand[0], cand[1]),
                )
                if cur.fetchone() is None:
                    target = cand
                    break
        assert target is not None, "expected an empty adjacent hex"

        t1, t2, t3 = (t["troop_id"] for t in s1["troops"])
        actions1 = [
            {"type": "move", "troop_id": t1, "to": {"q": target[0], "r": target[1]}},
            {"type": "move", "troop_id": t2, "to": {"q": target[0], "r": target[1]}},
            {"type": "defend", "troop_id": t3},
        ]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1, declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2

        after = svc.get_state(db_conn, match_id, auth1)
        assert _state_hex(after, t1) == target
        assert _state_hex(after, t2) == target
        assert _state_hex(after, t3) == origin
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_friendly_head_on_swap_applies(db_conn) -> None:
    """4.3: two friendly troops swapping hexes in the same turn both apply."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=46),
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

        # turn 1: move t1 out to an adjacent empty hex
        s1 = svc.get_state(db_conn, match_id, auth1)
        origin = (s1["troops"][0]["hex"]["q"], s1["troops"][0]["hex"]["r"])
        adjs = _adjacent_passable(db_conn, origin, match_id, exclude={origin})
        outer = next(
            (
                c
                for c in adjs
                if db_conn.execute(
                    "SELECT 1 FROM troops WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE",
                    (match_id, c[0], c[1]),
                ).fetchone()
                is None
            ),
            None,
        )
        assert outer is not None, "expected an empty adjacent hex"
        t1, t2, t3 = (t["troop_id"] for t in s1["troops"])
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "move", "troop_id": t1, "to": {"q": outer[0], "r": outer[1]}},
                     {"type": "defend", "troop_id": t2},
                     {"type": "defend", "troop_id": t3}],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        s1_t2 = svc.get_state(db_conn, match_id, auth1)
        assert _state_hex(s1_t2, t1) == outer

        # turn 2: head-on swap — t1 returns to origin while t2 moves out to outer
        actions = [
            {"type": "move", "troop_id": t1, "to": {"q": origin[0], "r": origin[1]}},
            {"type": "move", "troop_id": t2, "to": {"q": outer[0], "r": outer[1]}},
            {"type": "defend", "troop_id": t3},
        ]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions, declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        after = svc.get_state(db_conn, match_id, auth1)
        assert _state_hex(after, t1) == origin
        assert _state_hex(after, t2) == outer
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_enemy_head_on_swap_resolves_as_staged_combat(db_conn) -> None:
    """4.3: moves into enemy-occupied hexes classify as attacks and resolve per step."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=47),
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
        atk = s1["troops"][0]
        def_troop = s2["troops"][0]

        # stage a head-on pair: relocate t1 to A and t2 to B where A,B adjacent+empty
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.q, a.r, b.q, b.r
                FROM match_hex_terrain a
                JOIN match_hex_terrain b
                  ON b.match_id=a.match_id
                 AND (b.q,b.r) IN (
                   VALUES (a.q,a.r+1),(a.q,a.r-1),(a.q+1,a.r),
                          (a.q-1,a.r),(a.q+1,a.r-1),(a.q-1,a.r+1))
                LEFT JOIN troops ta
                  ON ta.match_id=a.match_id AND ta.q=a.q AND ta.r=a.r AND ta.alive=TRUE
                LEFT JOIN troops tb
                  ON tb.match_id=a.match_id AND tb.q=b.q AND tb.r=b.r AND tb.alive=TRUE
                WHERE a.match_id=%s
                  AND (a.terrain IN ('land','city') OR (a.terrain='water' AND a.is_ford))
                  AND (b.terrain IN ('land','city') OR (b.terrain='water' AND b.is_ford))
                  AND ta.troop_id IS NULL AND tb.troop_id IS NULL
                LIMIT 1
                """,
                (match_id,),
            )
            pair = cur.fetchone()
        assert pair is not None, "expected an adjacent empty hex pair"
        origin = (int(pair[0]), int(pair[1]))  # t1's staged hex (slot 1)
        def_hex = (int(pair[2]), int(pair[3]))  # t2's staged hex (slot 2)
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (origin[0], origin[1], match_id, atk["troop_id"]),
            )
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (def_hex[0], def_hex[1], match_id, def_troop["troop_id"]),
            )

        # simultaneous head-on attack declarations (no pass: steps stay pending)
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {
                    "type": "move",
                    "troop_id": atk["troop_id"],
                    "to": {"q": def_hex[0], "r": def_hex[1]},
                }
            ]
            + [{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"][1:]],
        )
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth2.slot,
            actions=[
                {
                    "type": "move",
                    "troop_id": s2["troops"][0]["troop_id"],
                    "to": {"q": origin[0], "r": origin[1]},
                }
            ]
            + [{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"][1:]],
        )

        # both contests formed with pending steps; force attacker-favorable dice
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.contest_id, c.target_q, c.target_r FROM combat_contests c
                WHERE c.match_id=%s AND c.turn_number=1
                """,
                (match_id,),
            )
            contests = cur.fetchall()
        assert len(contests) == 2
        for contest_id, _tq, _tr in contests:
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE combat_steps SET dice_a='[6]'::jsonb, dice_b='[1]'::jsonb
                    WHERE match_id=%s AND contest_id=%s AND step_index=0
                    """,
                    (match_id, contest_id),
                )

        # attacker of the defenders' hex submits first and wins the exchange
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attack_id FROM attacks
                WHERE match_id=%s AND turn_number=1 AND attacker_slot=%s
                  AND target_q=%s AND target_r=%s
                """,
                (match_id, auth1.slot, def_hex[0], def_hex[1]),
            )
            atk1_id = str(cur.fetchone()[0])
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=atk1_id,
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attack_id FROM attacks
                WHERE match_id=%s AND turn_number=1 AND attacker_slot=%s
                  AND target_q=%s AND target_r=%s
                """,
                (match_id, auth2.slot, origin[0], origin[1]),
            )
            atk2_id = str(cur.fetchone()[0])
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=atk2_id,
            slot=auth2.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )

        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is True
        after = svc.get_state(db_conn, match_id, auth1)
        # first mover won the exchange: occupies the opposing origin
        assert _state_hex(after, atk["troop_id"]) == def_hex
        after2 = svc.get_state(db_conn, match_id, auth2)
        assert _state_hex(after2, s2["troops"][0]["troop_id"]) is None
        # origin hex left empty (attacker left it, counter-attacker died en route)
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM troops WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE",
                (match_id, origin[0], origin[1]),
            )
            assert cur.fetchone() is None
    finally:
        _cleanup_match(db_conn, match_id)


# ---------------------------------------------------------------------------
# 4.4: seed disclosure reproduces every die of a resolved turn
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_disclosed_seed_reproduces_combat_dice(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=48, stp=3),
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

        # pool two attackers into an occupied-hex attack; leave it unassigned
        s1 = svc.get_state(db_conn, match_id, auth1)
        s2 = svc.get_state(db_conn, match_id, auth2)
        defender_hex = (s2["troops"][0]["hex"]["q"], s2["troops"][0]["hex"]["r"])
        adjs = _adjacent_passable(db_conn, defender_hex, match_id)
        assert adjs
        adj = adjs[0]
        with db_conn.cursor() as cur:
            for t in s1["troops"][:2]:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (adj[0], adj[1], match_id, t["troop_id"]),
                )
        actions1 = [
            {
                "type": "move",
                "troop_id": t["troop_id"],
                "to": {"q": defender_hex[0], "r": defender_hex[1]},
            }
            for t in s1["troops"][:2]
        ] + [{"type": "defend", "troop_id": s1["troops"][2]["troop_id"]}]
        turn_svc.submit_actions(db_conn, match_id=match_id, slot=auth1.slot, actions=actions1)
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )

        _force_deadline(db_conn, match_id)
        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is True

        after = svc.get_state(db_conn, match_id, auth1)
        disclosed = after["last_turn_seed"]
        assert disclosed is not None

        # every die of the resolved turn reproduces from the disclosed seed
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT contest_id, step_index, committed_a, committed_b, dice_a, dice_b
                FROM combat_steps WHERE match_id=%s
                """,
                (match_id,),
            )
            steps = cur.fetchall()
        assert steps, "expected persisted combat steps for the resolved turn"
        for contest_id, step_index, ca, cb, dice_a, dice_b in steps:
            assert list(dice_a) == combat_svc.roll_dice(
                disclosed, match_id, 1, contest_id, step_index, "a", ca
            )
            assert list(dice_b) == combat_svc.roll_dice(
                disclosed, match_id, 1, contest_id, step_index, "b", cb
            )
    finally:
        _cleanup_match(db_conn, match_id)


# ---------------------------------------------------------------------------
# 4.6: income-spawned troops are actionable only from the next turn
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_income_troops_act_next_turn_not_spawn_turn(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=49),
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
        cap = (s1["troops"][0]["hex"]["q"], s1["troops"][0]["hex"]["r"])

        # guarantee income (2 troops at turn-1 resolution)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO owned_hex_counters (match_id, slot, owned_hexes)
                VALUES (%s, %s, 6)
                ON CONFLICT (match_id, slot) DO UPDATE SET owned_hexes=6
                """,
                (match_id, auth1.slot),
            )

        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2
            cur.execute(
                """
                SELECT troop_id, q, r, spawned_turn FROM troops
                WHERE match_id=%s AND troop_id LIKE %s AND alive=TRUE
                """,
                (match_id, f"t_s{auth1.slot}_inc_t1_%"),
            )
            spawned = cur.fetchall()
        assert len(spawned) == 2
        assert all(int(r[3]) == 1 for r in spawned)  # created in the income step of turn 1
        assert all((int(r[1]), int(r[2])) == cap for r in spawned)

        # spawned troops act in the turn after they are awarded (turn 2)
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "defend", "troop_id": str(spawned[0][0])}],
        )
        assert any(a["troop_id"] == str(spawned[0][0]) for a in res["accepted"])

        # defensive guard: a troop dated a future turn cannot act (4.6 invariant)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                VALUES (%s,'t_future',%s,%s,%s,TRUE,99)
                """,
                (match_id, auth1.slot, cap[0], cap[1]),
            )
        res = turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[{"type": "defend", "troop_id": "t_future"}],
        )
        assert res["rejected"] and res["rejected"][0]["code"] == "not_actionable_yet"
    finally:
        _cleanup_match(db_conn, match_id)
