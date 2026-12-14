"""DB-backed integration tests for M6 economy/victory basics."""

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

        # give player 1 ownership of 7 hexes total for income (1 base + 7//3 == 3)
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

        # income spawned 3 troops at p1 capital (turn advanced)
        after = svc.get_state(db_conn, match_id, auth1)
        assert after["turn"] >= 2
        p1_at_cap = [
            t for t in after["troops"]
            if (t["hex"]["q"], t["hex"]["r"]) == cap_hex
        ]
        # started with 3 at capital, plus 3 income spawned
        assert len(p1_at_cap) >= 6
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

        # p1 has 0 troops before income but owns 3 hexes -> should respawn 2 and not be eliminated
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

        # eliminate p2 by removing troops and denying income (occupy p2 capital)
        with db_conn.cursor() as cur:
            cur.execute("UPDATE troops SET alive=FALSE WHERE match_id=%s AND slot=2", (match_id,))
            cur.execute(
                "UPDATE owned_hex_counters SET owned_hexes=0 WHERE match_id=%s AND slot=2",
                (match_id,),
            )
            cur.execute(
                "SELECT q,r FROM designated_capitals WHERE match_id=%s AND slot=2",
                (match_id,),
            )
            cap2 = cur.fetchone()
            assert cap2 is not None
            cur.execute(
                """
                INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                VALUES (%s,'t_s1_block',1,%s,%s,TRUE,1)
                ON CONFLICT (match_id, troop_id) DO NOTHING
                """,
                (match_id, int(cap2[0]), int(cap2[1])),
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
            # block income without triggering 2p mutual swap
            cur.execute(
                "SELECT slot,q,r FROM designated_capitals WHERE match_id=%s ORDER BY slot",
                (match_id,),
            )
            caps = cur.fetchall()
            for i, (_slot, q, r) in enumerate(caps):
                cur.execute(
                    """
                    INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                    VALUES (%s,%s,%s,%s,%s,TRUE,1)
                    """,
                    (match_id, f"t_block_{i}", 99, int(q), int(r)),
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


# ---------------------------------------------------------------------------
# Helpers for the M6 breadth tests below
# ---------------------------------------------------------------------------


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


def _cap_of(db_conn, match_id: UUID, slot: int) -> tuple[int, int]:
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT q, r FROM designated_capitals WHERE match_id=%s AND slot=%s",
            (match_id, slot),
        )
        row = cur.fetchone()
    assert row is not None
    return (int(row[0]), int(row[1]))


def _set_owned(db_conn, match_id: UUID, slot: int, n: int) -> None:
    with db_conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO owned_hex_counters (match_id, slot, owned_hexes)
            VALUES (%s, %s, %s)
            ON CONFLICT (match_id, slot) DO UPDATE SET owned_hexes=EXCLUDED.owned_hexes
            """,
            (match_id, slot, n),
        )


def _income_count(db_conn, match_id: UUID, pattern: str) -> int:
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM troops WHERE match_id=%s AND troop_id LIKE %s",
            (match_id, pattern),
        )
        return int(cur.fetchone()[0])


def _hex_owner(db_conn, match_id: UUID, hex_: tuple[int, int]) -> int | None:
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT owner_slot FROM hex_state WHERE match_id=%s AND q=%s AND r=%s",
            (match_id, hex_[0], hex_[1]),
        )
        row = cur.fetchone()
    return None if row is None or row[0] is None else int(row[0])


def _turn_number(db_conn, match_id: UUID) -> int:
    with db_conn.cursor() as cur:
        cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
        return int(cur.fetchone()[0])


def _force_step_dice(db_conn, match_id: UUID, turn: int, dice_a: str, dice_b: str) -> str:
    """Force dice on the turn's single pending step 0; return its attack_id."""
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT contest_id FROM combat_contests WHERE match_id=%s AND turn_number=%s",
            (match_id, turn),
        )
        contest_id = str(cur.fetchone()[0])
        cur.execute(
            """
            UPDATE combat_steps SET dice_a=%s::jsonb, dice_b=%s::jsonb
            WHERE match_id=%s AND contest_id=%s AND step_index=0
            """,
            (dice_a, dice_b, match_id, contest_id),
        )
        cur.execute(
            """
            SELECT attack_id FROM attacks
            WHERE match_id=%s AND turn_number=%s AND contest_id=%s
            """,
            (match_id, turn, contest_id),
        )
        return str(cur.fetchone()[0])


# ---------------------------------------------------------------------------
# 6.1/6.2: capture denies income, holding keeps it denied, regain resumes it
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_capital_capture_denies_income_then_regain_resumes(db_conn) -> None:
    match_id, auth1, auth2 = _new_match(db_conn, seed=82)
    try:
        cap1 = _cap_of(db_conn, match_id, auth1.slot)
        adjs = _adjacent_passable(db_conn, cap1, match_id, exclude={cap1})
        assert len(adjs) >= 2, "expected two staging hexes next to the capital"
        stage_p2, stage_p1 = adjs[0], adjs[1]
        with db_conn.cursor() as cur:
            # p2 stages two attackers next to cap1; p1 keeps only t_s1_1 defending
            for tid in ("t_s2_1", "t_s2_2"):
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (stage_p2[0], stage_p2[1], match_id, tid),
                )
            for tid in ("t_s1_2", "t_s1_3"):
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (stage_p1[0], stage_p1[1], match_id, tid),
                )
        _set_owned(db_conn, match_id, auth1.slot, 6)
        _set_owned(db_conn, match_id, auth2.slot, 6)

        # turn 1: p2's staged pair pools an occupied attack onto cap1 (t_s1_1 defends)
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {"type": "defend", "troop_id": "t_s1_1"},
                {"type": "defend", "troop_id": "t_s1_2"},
                {"type": "defend", "troop_id": "t_s1_3"},
            ],
            declare_pass=True,
        )
        # no pass: the attack must stay addressable for its assignment
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth2.slot,
            actions=[
                {"type": "move", "troop_id": "t_s2_1", "to": {"q": cap1[0], "r": cap1[1]}},
                {"type": "move", "troop_id": "t_s2_2", "to": {"q": cap1[0], "r": cap1[1]}},
                {"type": "defend", "troop_id": "t_s2_3"},
            ],
        )
        atk_id = _force_step_dice(db_conn, match_id, 1, "[6,6]", "[1]")
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=atk_id,
            slot=auth2.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is True
        assert _turn_number(db_conn, match_id) == 2

        # defender died, both attackers advanced, ownership flipped to p2
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM troops WHERE match_id=%s AND troop_id='t_s1_1' "
                "AND alive=TRUE",
                (match_id,),
            )
            assert int(cur.fetchone()[0]) == 0
            cur.execute(
                """
                SELECT COUNT(*) FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot=%s
                """,
                (match_id, cap1[0], cap1[1], auth2.slot),
            )
            assert int(cur.fetchone()[0]) == 2
        assert _hex_owner(db_conn, match_id, cap1) == auth2.slot
        # captured capital denies p1 income; p2 income normal at its own capital
        assert _income_count(db_conn, match_id, f"t_s{auth1.slot}_inc_t1_%") == 0
        assert _income_count(db_conn, match_id, f"t_s{auth2.slot}_inc_t1_%") == 3

        # turn 2: capital held -> p1 income stays denied
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        assert _turn_number(db_conn, match_id) == 3
        assert _income_count(db_conn, match_id, f"t_s{auth1.slot}_inc_t2_%") == 0

        # turn 3: p1's staged pair retakes the capital (2v2, forced attacker dice)
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth1.slot,
            actions=[
                {"type": "move", "troop_id": "t_s1_2", "to": {"q": cap1[0], "r": cap1[1]}},
                {"type": "move", "troop_id": "t_s1_3", "to": {"q": cap1[0], "r": cap1[1]}},
            ],
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        atk_id = _force_step_dice(db_conn, match_id, 3, "[6,6]", "[1,1]")
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=atk_id,
            slot=auth1.slot,
            pairs=[
                {"attacker_index": 0, "defender_index": 0},
                {"attacker_index": 1, "defender_index": 1},
            ],
        )
        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is True
        assert _turn_number(db_conn, match_id) == 4
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot=%s
                """,
                (match_id, cap1[0], cap1[1], auth2.slot),
            )
            assert int(cur.fetchone()[0]) == 0
        assert _hex_owner(db_conn, match_id, cap1) == auth1.slot
        # regained capital resumes income
        assert _income_count(db_conn, match_id, f"t_s{auth1.slot}_inc_t3_%") == 3
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_capital_suspension_lifted_when_vacated(db_conn) -> None:
    match_id, auth1, auth2 = _new_match(db_conn, seed=83)
    try:
        cap1 = _cap_of(db_conn, match_id, auth1.slot)
        _set_owned(db_conn, match_id, auth1.slot, 6)
        # p2 occupies p1's capital (teleported in; income suspends on presence)
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id='t_s2_1'",
                (cap1[0], cap1[1], match_id),
            )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        assert _turn_number(db_conn, match_id) == 2
        assert _income_count(db_conn, match_id, f"t_s{auth1.slot}_inc_t1_%") == 0

        # turn 2: p2 vacates to an adjacent empty hex -> suspension lifts
        vacate_to = None
        for cand in _adjacent_passable(db_conn, cap1, match_id, exclude={cap1}):
            with db_conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM troops WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE",
                    (match_id, cand[0], cand[1]),
                )
                if cur.fetchone() is None:
                    vacate_to = cand
                    break
        assert vacate_to is not None, "expected an empty adjacent hex to vacate into"
        turn_svc.submit_actions(
            db_conn,
            match_id=match_id,
            slot=auth2.slot,
            actions=[
                {
                    "type": "move",
                    "troop_id": "t_s2_1",
                    "to": {"q": vacate_to[0], "r": vacate_to[1]},
                }
            ],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        assert _turn_number(db_conn, match_id) == 3
        assert _income_count(db_conn, match_id, f"t_s{auth1.slot}_inc_t2_%") == 3
    finally:
        _cleanup_match(db_conn, match_id)


# ---------------------------------------------------------------------------
# 6.2: 2-player mutual capital swap (and its non-mutual absence)
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_2p_mutual_capital_swap_with_income_after_swap(db_conn) -> None:
    match_id, auth1, auth2 = _new_match(db_conn, seed=84)
    try:
        cap1 = _cap_of(db_conn, match_id, auth1.slot)
        cap2 = _cap_of(db_conn, match_id, auth2.slot)
        with db_conn.cursor() as cur:
            # leave one troop per player; each sits on the OTHER player's capital
            for tid in ("t_s1_2", "t_s1_3", "t_s2_2", "t_s2_3"):
                cur.execute(
                    "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                    (match_id, tid),
                )
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id='t_s1_1'",
                (cap2[0], cap2[1], match_id),
            )
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id='t_s2_1'",
                (cap1[0], cap1[1], match_id),
            )
        # owned=7 (income 3: 1 base + 2 territory) leaves both counters >= 6 after the capital
        # ownership flips caused by the post-swap income spawns themselves
        _set_owned(db_conn, match_id, auth1.slot, 7)
        _set_owned(db_conn, match_id, auth2.slot, 7)

        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        with db_conn.cursor() as cur:
            cur.execute("SELECT state FROM matches WHERE match_id=%s", (match_id,))
            assert cur.fetchone()[0] == "ACTIVE"
            cur.execute(
                "SELECT slot, q, r FROM designated_capitals WHERE match_id=%s "
                "AND slot IN (%s,%s)",
                (match_id, auth1.slot, auth2.slot),
            )
            caps = {int(r[0]): (int(r[1]), int(r[2])) for r in cur.fetchall()}
        assert _turn_number(db_conn, match_id) == 2
        assert caps[auth1.slot] == cap2, "p1's capital should swap to the old cap2"
        assert caps[auth2.slot] == cap1, "p2's capital should swap to the old cap1"
        # income after swap spawns at each player's NEW capital
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT q, r, COUNT(*) FROM troops
                WHERE match_id=%s AND troop_id LIKE %s AND alive=TRUE
                GROUP BY q, r
                """,
                (match_id, f"t_s{auth1.slot}_inc_t1_%"),
            )
            rows = cur.fetchall()
        assert len(rows) == 1
        assert (int(rows[0][0]), int(rows[0][1])) == cap2 and int(rows[0][2]) == 3
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT q, r, COUNT(*) FROM troops
                WHERE match_id=%s AND troop_id LIKE %s AND alive=TRUE
                GROUP BY q, r
                """,
                (match_id, f"t_s{auth2.slot}_inc_t1_%"),
            )
            rows = cur.fetchall()
        assert len(rows) == 1
        assert (int(rows[0][0]), int(rows[0][1])) == cap1 and int(rows[0][2]) == 3
        # the swap is recorded in the turn delta effects
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT delta FROM turn_deltas WHERE match_id=%s AND turn_number=1",
                (match_id,),
            )
            delta = cur.fetchone()[0]
        econ = (delta or {}).get("effects", {}).get("economy", {})
        assert econ.get("capital_swap_2p") is True
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_non_mutual_capital_occupation_no_swap(db_conn) -> None:
    match_id, auth1, auth2 = _new_match(db_conn, seed=85)
    try:
        cap1 = _cap_of(db_conn, match_id, auth1.slot)
        cap2 = _cap_of(db_conn, match_id, auth2.slot)
        with db_conn.cursor() as cur:
            # only ONE direction occupied: p1 t1 sits on cap2, cap1 stays p1-held
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id='t_s1_1'",
                (cap2[0], cap2[1], match_id),
            )
        _set_owned(db_conn, match_id, auth1.slot, 6)
        _set_owned(db_conn, match_id, auth2.slot, 6)

        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        assert _turn_number(db_conn, match_id) == 2
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT slot, q, r FROM designated_capitals WHERE match_id=%s "
                "AND slot IN (%s,%s)",
                (match_id, auth1.slot, auth2.slot),
            )
            caps = {int(r[0]): (int(r[1]), int(r[2])) for r in cur.fetchall()}
        assert caps[auth1.slot] == cap1, "capitals must not swap on one-sided occupation"
        assert caps[auth2.slot] == cap2
        # p2's capital is occupied by an enemy -> p2 income denied; p1 income normal
        assert _income_count(db_conn, match_id, f"t_s{auth1.slot}_inc_t1_%") == 3
        assert _income_count(db_conn, match_id, f"t_s{auth2.slot}_inc_t1_%") == 0
    finally:
        _cleanup_match(db_conn, match_id)
