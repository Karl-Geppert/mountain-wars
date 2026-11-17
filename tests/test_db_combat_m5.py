"""DB-backed integration tests for M5 staged combat (contests and steps)."""

from __future__ import annotations

import json
from typing import Any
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


def _create_req(*, seed: int = 99, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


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


def _inject_occupied_step(
    db_conn,
    match_id: UUID,
    *,
    turn: int,
    atk_slot: int,
    def_slot: int | None,
    atk_dice: list[int],
    def_dice: list[int],
    atk_troops: list[tuple[str, int, int]] | None = None,
    target: tuple[int, int] = (0, 0),
    contest_id: str = "cst_t",
    attack_id: str = "atk_t",
) -> tuple[str, str]:
    """Inject an occupied contest with a pending step carrying fixed dice."""
    with db_conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO combat_contests
                (match_id, turn_number, contest_id, kind, target_q, target_r)
            VALUES (%s,%s,%s,'occupied',%s,%s)
            """,
            (match_id, turn, contest_id, target[0], target[1]),
        )
        cur.execute(
            """
            INSERT INTO attacks (
                match_id, turn_number, attack_id, attacker_slot, defender_slot,
                target_q, target_r, kind, status, contest_id
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,'occupied','awaiting_assignment',%s)
            """,
            (match_id, turn, attack_id, atk_slot, def_slot, target[0], target[1], contest_id),
        )
        for tid, oq, orr in atk_troops or []:
            cur.execute(
                """
                INSERT INTO attack_troops (match_id, attack_id, troop_id, slot, origin_q, origin_r)
                VALUES (%s,%s,%s,%s,%s,%s)
                """,
                (match_id, attack_id, tid, atk_slot, oq, orr),
            )
        cur.execute(
            """
            INSERT INTO combat_steps (
                match_id, contest_id, step_index, kind, side_a_slot, side_b_slot,
                requires_b_assignment, dice_a, dice_b, committed_a, committed_b
            ) VALUES (%s,%s,0,'occupied',%s,%s,FALSE,%s::jsonb,%s::jsonb,%s,%s)
            """,
            (
                match_id,
                contest_id,
                atk_slot,
                def_slot,
                json.dumps(atk_dice),
                json.dumps(def_dice),
                len(atk_dice),
                len(def_dice),
            ),
        )
    return contest_id, attack_id


def _inject_contested_pair_step(
    db_conn,
    match_id: UUID,
    *,
    turn: int,
    slot_a: int,
    slot_b: int,
    troops_a: list[tuple[str, int, int]],
    troops_b: list[tuple[str, int, int]],
    dice_a: list[int],
    dice_b: list[int],
    target: tuple[int, int] = (0, 0),
    contest_id: str = "cst_c",
) -> str:
    """Inject a contested-entry contest with a pending pair step with fixed dice."""
    with db_conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO combat_contests
                (match_id, turn_number, contest_id, kind, target_q, target_r)
            VALUES (%s,%s,%s,'contested_entry',%s,%s)
            """,
            (match_id, turn, contest_id, target[0], target[1]),
        )
        for slot, troops in ((slot_a, troops_a), (slot_b, troops_b)):
            aid = f"atk_s{slot}"
            cur.execute(
                """
                INSERT INTO attacks (
                    match_id, turn_number, attack_id, attacker_slot, defender_slot,
                    target_q, target_r, kind, status, contest_id
                ) VALUES (%s,%s,%s,%s,NULL,%s,%s,'contested_entry','awaiting_assignment',%s)
                """,
                (match_id, turn, aid, slot, target[0], target[1], contest_id),
            )
            for tid, oq, orr in troops:
                cur.execute(
                    """
                    INSERT INTO attack_troops
                        (match_id, attack_id, troop_id, slot, origin_q, origin_r)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    """,
                    (match_id, aid, tid, slot, oq, orr),
                )
        cur.execute(
            """
            INSERT INTO combat_steps (
                match_id, contest_id, step_index, kind, side_a_slot, side_b_slot,
                requires_b_assignment, dice_a, dice_b, committed_a, committed_b
            ) VALUES (%s,%s,0,'contested_pair',%s,%s,TRUE,%s::jsonb,%s::jsonb,%s,%s)
            """,
            (
                match_id,
                contest_id,
                slot_a,
                slot_b,
                json.dumps(dice_a),
                json.dumps(dice_b),
                len(dice_a),
                len(dice_b),
            ),
        )
    return contest_id


def _place_troops(
    db_conn, match_id: UUID, slot: int, troop_specs: list[tuple[str, int, int]]
) -> None:
    with db_conn.cursor() as cur:
        for tid, q, r in troop_specs:
            cur.execute(
                """
                INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                VALUES (%s,%s,%s,%s,%s,TRUE,1)
                """,
                (match_id, tid, slot, q, r),
            )


def _setup_one_on_one(db_conn, match_id: UUID, atk_slot: int, def_slot: int) -> None:
    """Reset the map to one attacker at (1,0) and one defender at (0,0)."""
    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE hex_state SET owner_slot=NULL, troop_count=0 WHERE match_id=%s",
            (match_id,),
        )
        cur.execute("DELETE FROM combat_steps WHERE match_id=%s", (match_id,))
        cur.execute("DELETE FROM combat_contests WHERE match_id=%s", (match_id,))
        cur.execute("DELETE FROM attack_troops WHERE match_id=%s", (match_id,))
        cur.execute("DELETE FROM attacks WHERE match_id=%s", (match_id,))
        cur.execute("DELETE FROM troops WHERE match_id=%s", (match_id,))
        cur.execute(
            """
            INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
            VALUES (%s,'atk_t',%s,1,0,TRUE,1), (%s,'def_t',%s,0,0,TRUE,1)
            """,
            (match_id, atk_slot, match_id, def_slot),
        )
        cur.execute(
            """
            UPDATE hex_state SET owner_slot=%s, troop_count=1
            WHERE match_id=%s AND q=0 AND r=0
            """,
            (def_slot, match_id),
        )


def _state_hex(svc_state: dict[str, Any], troop_id: str) -> tuple[int, int] | None:
    for t in svc_state["troops"]:
        if t["troop_id"] == troop_id:
            return (int(t["hex"]["q"]), int(t["hex"]["r"]))
    return None


@pytest.mark.db
def test_attack_move_creates_and_resolves_repelled(db_conn) -> None:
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

        actions1 = [
            {
                "type": "move",
                "troop_id": attacker["troop_id"],
                "to": {"q": defender_hex[0], "r": defender_hex[1]},
            }
        ]
        for t in s1["troops"][1:]:
            actions1.append({"type": "defend", "troop_id": t["troop_id"]})
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1, declare_pass=True
        )
        actions2 = [{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=actions2, declare_pass=True
        )

        # attack formed at intake; unassigned at window close => repelled
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attack_id, status, kind, contest_id FROM attacks
                WHERE match_id=%s AND turn_number=1
                """,
                (match_id,),
            )
            attacks = cur.fetchall()
        assert attacks, "expected an attack record"
        attack_id, status, kind, contest_id = attacks[0]
        assert kind == "occupied"
        assert status == "repelled"
        assert contest_id is not None

        # per-step dice were rolled for the troops committed/present at that step
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT dice_a, dice_b, committed_a, committed_b FROM combat_steps
                WHERE match_id=%s AND contest_id=%s
                """,
                (match_id, contest_id),
            )
            dice_a, dice_b, committed_a, committed_b = cur.fetchone()
        assert len(dice_a) == committed_a == 1
        assert len(dice_b) == committed_b == len(s2["troops"])

        # unassigned => repelled, attacker returns to origin
        after = svc.get_state(db_conn, match_id, auth1)
        pos = _state_hex(after, attacker["troop_id"])
        assert pos == adj
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_contested_entry_unassigned_both_forfeit_and_die(db_conn) -> None:
    """Two entrants into an empty hex with no assignments: both forfeit the pairing."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=101),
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
        t1 = s1["troops"][0]["troop_id"]
        t2 = s2["troops"][0]["troop_id"]

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT h.q, h.r
                FROM hex_state h
                JOIN match_hex_terrain t ON t.match_id=h.match_id AND t.q=h.q AND t.r=h.r
                WHERE h.match_id=%s AND h.troop_count=0
                  AND (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
                LIMIT 50
                """,
                (match_id,),
            )
            candidates = [(int(r[0]), int(r[1])) for r in cur.fetchall()]
        target = None
        adj1 = adj2 = None
        for tq, tr in candidates:
            nbs = _adjacent_passable(db_conn, (tq, tr), match_id)
            if len(nbs) >= 2:
                target = (tq, tr)
                adj1, adj2 = nbs[0], nbs[1]
                break
        assert target and adj1 and adj2

        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (adj1[0], adj1[1], match_id, t1),
            )
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (adj2[0], adj2[1], match_id, t2),
            )

        actions1 = [{"type": "move", "troop_id": t1, "to": {"q": target[0], "r": target[1]}}]
        actions1 += [{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"][1:]]
        actions2 = [{"type": "move", "troop_id": t2, "to": {"q": target[0], "r": target[1]}}]
        actions2 += [{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"][1:]]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1, declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=actions2, declare_pass=True
        )

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attack_id, status, kind FROM attacks
                WHERE match_id=%s AND turn_number=1 ORDER BY attacker_slot
                """,
                (match_id,),
            )
            attacks = cur.fetchall()
            cur.execute(
                """
                SELECT c.winner_slot, s.status FROM combat_contests c
                JOIN combat_steps s ON s.match_id=c.match_id AND s.contest_id=c.contest_id
                WHERE c.match_id=%s AND c.turn_number=1
                """,
                (match_id,),
            )
            winner_slot, step_status = cur.fetchone()
        assert len(attacks) == 2
        assert all(r[2] == "contested_entry" for r in attacks)
        assert all(r[1] == "repelled" for r in attacks)
        # neither side submitted: both forfeit (maximal losses) => both die, nobody occupies
        assert step_status == "forfeited"
        assert winner_slot is None
        after1 = svc.get_state(db_conn, match_id, auth1)
        after2 = svc.get_state(db_conn, match_id, auth2)
        assert _state_hex(after1, t1) is None
        assert _state_hex(after2, t2) is None
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_three_way_contested_forfeits_leave_sole_survivor_occupying(db_conn) -> None:
    """3-way contested, no assignments: (s1,s2) mutual forfeit wipes both; s3 occupies."""
    apply_migrations(db_conn)
    bots = [svc.register_bot(db_conn, name=f"b{i}") for i in range(1, 4)]
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=909, player_count=3),
        creator_bot_id=bots[0]["bot_id"],
        creator_secret=bots[0]["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, bots[1]["bot_id"], bots[1]["secret"])
        j3 = svc.join_match(db_conn, match_id, bots[2]["bot_id"], bots[2]["secret"])
        auths = [
            svc.authenticate_match_token(db_conn, match_id, created["credentials"]["match_token"]),
            svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"]),
            svc.authenticate_match_token(db_conn, match_id, j3["credentials"]["match_token"]),
        ]
        svc.start_match(db_conn, match_id, auths[0])

        states = [svc.get_state(db_conn, match_id, a) for a in auths]
        troop_ids = [s["troops"][0]["troop_id"] for s in states]

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT h.q, h.r
                FROM hex_state h
                JOIN match_hex_terrain t ON t.match_id=h.match_id AND t.q=h.q AND t.r=h.r
                WHERE h.match_id=%s AND h.troop_count=0
                  AND (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
                LIMIT 80
                """,
                (match_id,),
            )
            candidates = [(int(r[0]), int(r[1])) for r in cur.fetchall()]

        target = None
        adjs: list[tuple[int, int]] = []
        for tq, tr in candidates:
            nbs = _adjacent_passable(db_conn, (tq, tr), match_id)
            uniq: list[tuple[int, int]] = []
            for n in nbs:
                if n not in uniq:
                    uniq.append(n)
            if len(uniq) >= 3:
                target = (tq, tr)
                adjs = uniq[:3]
                break
        assert target and len(adjs) == 3

        for tid, spot in zip(troop_ids, adjs, strict=True):
            with db_conn.cursor() as cur:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (spot[0], spot[1], match_id, tid),
                )

        for i, auth in enumerate(auths):
            acts = [
                {
                    "type": "move",
                    "troop_id": troop_ids[i],
                    "to": {"q": target[0], "r": target[1]},
                }
            ]
            for t in states[i]["troops"][1:]:
                acts.append({"type": "defend", "troop_id": t["troop_id"]})
            turn_svc.submit_actions(
                db_conn, match_id=match_id, slot=auth.slot, actions=acts, declare_pass=True
            )

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attacker_slot, status FROM attacks
                WHERE match_id=%s AND turn_number=1 ORDER BY attacker_slot
                """,
                (match_id,),
            )
            attacks = {int(r[0]): str(r[1]) for r in cur.fetchall()}
            cur.execute(
                """
                SELECT winner_slot, status FROM combat_contests
                WHERE match_id=%s AND turn_number=1
                """,
                (match_id,),
            )
            winner_slot, contest_status = cur.fetchone()
        assert len(attacks) == 3
        assert contest_status == "resolved"
        # slots 1,2 forfeited their pairing and died; slot 3 is sole survivor and occupies
        assert winner_slot == auths[2].slot
        assert attacks[auths[2].slot] == "resolved"
        after = svc.get_state(db_conn, match_id, auths[2])
        pos = _state_hex(after, troop_ids[2])
        assert pos == target
        after1 = svc.get_state(db_conn, match_id, auths[0])
        after2 = svc.get_state(db_conn, match_id, auths[1])
        assert _state_hex(after1, troop_ids[0]) is None
        assert _state_hex(after2, troop_ids[1]) is None
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_pooled_attack_rolls_one_die_per_attacking_troop(db_conn) -> None:
    """5.1/5.2: pooled move into target rolls one die per troop on both sides."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=505, stp=3),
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
        def_hex = (s2["troops"][0]["hex"]["q"], s2["troops"][0]["hex"]["r"])
        adjs = _adjacent_passable(db_conn, def_hex, match_id)
        assert adjs
        adj = adjs[0]
        extra_ids = ["atk_extra_1", "atk_extra_2"]
        with db_conn.cursor() as cur:
            for t in s1["troops"]:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (adj[0], adj[1], match_id, t["troop_id"]),
                )
            for tid in extra_ids:
                cur.execute(
                    """
                    INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                    VALUES (%s,%s,%s,%s,%s,TRUE,1)
                    """,
                    (match_id, tid, auth1.slot, adj[0], adj[1]),
                )

        attackers = [t["troop_id"] for t in s1["troops"]] + extra_ids
        actions1 = [
            {
                "type": "move",
                "troop_id": tid,
                "to": {"q": def_hex[0], "r": def_hex[1]},
            }
            for tid in attackers
        ]
        actions2 = [{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1, declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=actions2, declare_pass=True
        )

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.contest_id, s.dice_a, s.dice_b FROM combat_contests c
                JOIN combat_steps s ON s.match_id=c.match_id AND s.contest_id=c.contest_id
                WHERE c.match_id=%s AND c.turn_number=1
                """,
                (match_id,),
            )
            rows = cur.fetchall()
        assert len(rows) == 1
        contest_id, dice_a, dice_b = rows[0]
        # pooled: 5 attack dice for 5 committed troops
        assert len(dice_a) == 5
        assert len(dice_b) == len(s2["troops"])

        # one attack unit per (target, attacker) pooling all entering troops
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM attacks WHERE match_id=%s AND turn_number=1",
                (match_id,),
            )
            assert int(cur.fetchone()[0]) == 1
            cur.execute(
                """
                SELECT COUNT(*) FROM attack_troops at
                JOIN attacks a ON a.match_id=at.match_id AND a.attack_id=at.attack_id
                WHERE a.match_id=%s AND a.contest_id=%s
                """,
                (match_id, contest_id),
            )
            assert int(cur.fetchone()[0]) == 5
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_assignment_rejects_die_values_non_injective_and_unknown_index(db_conn) -> None:
    """5.4: assignment must be index-only, injective, and reference known indices."""
    from mountain_wars.services.matches import ServiceError

    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=606),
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
        _setup_one_on_one(db_conn, match_id, auth1.slot, auth2.slot)
        _inject_occupied_step(
            db_conn,
            match_id,
            turn=1,
            atk_slot=auth1.slot,
            def_slot=auth2.slot,
            atk_dice=[6, 5],
            def_dice=[4],
            atk_troops=[("atk_t", 1, 0)],
        )

        with pytest.raises(ServiceError) as ei:
            combat_svc.submit_assignment(
                db_conn,
                match_id=match_id,
                attack_id="atk_t",
                slot=auth1.slot,
                pairs=[{"attacker_index": 0, "defender_index": 0, "value": 6}],
            )
        assert ei.value.code == "invalid_assignment"

        with pytest.raises(ServiceError) as ei2:
            combat_svc.submit_assignment(
                db_conn,
                match_id=match_id,
                attack_id="atk_t",
                slot=auth1.slot,
                pairs=[
                    {"attacker_index": 0, "defender_index": 0},
                    {"attacker_index": 1, "defender_index": 0},
                ],
            )
        assert ei2.value.code == "invalid_assignment"

        with pytest.raises(ServiceError) as ei3:
            combat_svc.submit_assignment(
                db_conn,
                match_id=match_id,
                attack_id="atk_t",
                slot=auth1.slot,
                pairs=[{"attacker_index": 5, "defender_index": 0}],
            )
        assert ei3.value.code == "invalid_assignment"
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_entrenchment_bonus_applied_in_staged_step(db_conn) -> None:
    """5.5: entrenched defense applies +1 (capped at 6) to defense comparisons."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=303),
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
        _setup_one_on_one(db_conn, match_id, auth1.slot, auth2.slot)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO entrenchment_tenure (
                    match_id, q, r, controlling_slot, control_start_turn
                )
                VALUES (%s,0,0,%s,-10)
                ON CONFLICT (match_id, q, r, controlling_slot)
                DO UPDATE SET control_start_turn=EXCLUDED.control_start_turn
                """,
                (match_id, auth2.slot),
            )
        _inject_occupied_step(
            db_conn,
            match_id,
            turn=1,
            atk_slot=auth1.slot,
            def_slot=auth2.slot,
            atk_dice=[5],
            def_dice=[5],
            atk_troops=[("atk_t", 1, 0)],
        )

        res = combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_t",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        assert res["status"] == "assigned"
        assert res["step_status"] == "resolved"

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='atk_t'
                """,
                (match_id,),
            )
            q, r, alive = cur.fetchone()
            cur.execute(
                "SELECT outcome FROM combat_steps WHERE match_id=%s AND contest_id='cst_t'",
                (match_id,),
            )
            outcome = cur.fetchone()[0]
        # entrenched 5 vs raw 5 => effective 6 beats 5: attacker loses the pair
        assert outcome["entrenched"] is True
        assert outcome["success"] is False
        assert alive is False
        assert (int(q), int(r)) == (1, 0)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_entrenchment_tenure_resets_on_capture(db_conn) -> None:
    """5.10 subset: losing control clears defender tenure for captured hex."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=707),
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
        _setup_one_on_one(db_conn, match_id, auth1.slot, auth2.slot)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO entrenchment_tenure (
                    match_id, q, r, controlling_slot, control_start_turn
                ) VALUES (%s,0,0,%s,-10)
                ON CONFLICT (match_id, q, r, controlling_slot)
                DO UPDATE SET control_start_turn=EXCLUDED.control_start_turn
                """,
                (match_id, auth2.slot),
            )
        _inject_occupied_step(
            db_conn,
            match_id,
            turn=1,
            atk_slot=auth1.slot,
            def_slot=auth2.slot,
            atk_dice=[6],
            def_dice=[1],
            atk_troops=[("atk_t", 1, 0)],
        )
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_t",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        # reconcile affected hexes as turn resolution would
        turn_svc._reconcile_hex_control(db_conn, match_id, 1, [[0, 0], [1, 0]])

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM entrenchment_tenure
                WHERE match_id=%s AND q=0 AND r=0 AND controlling_slot=%s
                """,
                (match_id, auth2.slot),
            )
            assert cur.fetchone() is None
            cur.execute(
                """
                SELECT controlling_slot, control_start_turn
                FROM entrenchment_tenure
                WHERE match_id=%s AND q=0 AND r=0
                """,
                (match_id,),
            )
            rows = cur.fetchall()
        assert len(rows) == 1
        assert int(rows[0][0]) == auth1.slot
        assert int(rows[0][1]) == 1
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_occupied_attack_success_and_failure_outcomes(db_conn) -> None:
    """5.6: success occupies with survivors; failure returns survivors to origin."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=808),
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

        def setup(dice_a: list[int], dice_b: list[int], troops: list[tuple[str, int, int]]):
            _setup_one_on_one(db_conn, match_id, auth1.slot, auth2.slot)
            if len(troops) > 1:
                _place_troops(db_conn, match_id, auth1.slot, troops[1:])
            _inject_occupied_step(
                db_conn,
                match_id,
                turn=1,
                atk_slot=auth1.slot,
                def_slot=auth2.slot,
                atk_dice=dice_a,
                def_dice=dice_b,
                atk_troops=troops,
                contest_id="cst_o",
                attack_id="atk_o",
            )

        # failure: tie is won by the defender => attacker troop dies at origin hex
        setup([4], [4], [("atk_t", 1, 0)])
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_o",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='atk_t'",
                (match_id,),
            )
            q, r, alive = cur.fetchone()
        assert alive is False
        assert (int(q), int(r)) == (1, 0)

        # success: attacker higher => occupies target with survivors
        setup([6], [1], [("atk_t", 1, 0)])
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_o",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='atk_t'",
                (match_id,),
            )
            q, r, alive = cur.fetchone()
        assert alive is True
        assert (int(q), int(r)) == (0, 0)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_multiple_attackers_on_occupied_hex_resolve_in_slot_order(db_conn) -> None:
    """5.8: attacker steps materialize in deterministic (slot) order."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    b3 = svc.register_bot(db_conn, name="b3")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=404, player_count=3),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        j3 = svc.join_match(db_conn, match_id, b3["bot_id"], b3["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
        auth3 = svc.authenticate_match_token(db_conn, match_id, j3["credentials"]["match_token"])
        svc.start_match(db_conn, match_id, auth1)

        s1 = svc.get_state(db_conn, match_id, auth1)
        s2 = svc.get_state(db_conn, match_id, auth2)
        s3 = svc.get_state(db_conn, match_id, auth3)
        def_hex = (s2["troops"][0]["hex"]["q"], s2["troops"][0]["hex"]["r"])
        a1 = s1["troops"][0]["troop_id"]
        a3 = s3["troops"][0]["troop_id"]

        nbs = _adjacent_passable(db_conn, def_hex, match_id)
        assert len(nbs) >= 2
        adj1, adj3 = nbs[0], nbs[1]
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (adj1[0], adj1[1], match_id, a1),
            )
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (adj3[0], adj3[1], match_id, a3),
            )

        def acts_for(state, moving_tid, to_hex):
            acts = [
                {
                    "type": "move",
                    "troop_id": moving_tid,
                    "to": {"q": to_hex[0], "r": to_hex[1]},
                }
            ]
            for t in state["troops"]:
                if t["troop_id"] != moving_tid:
                    acts.append({"type": "defend", "troop_id": t["troop_id"]})
            return acts

        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth3.slot,
            actions=acts_for(s3, a3, def_hex), declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot,
            actions=acts_for(s1, a1, def_hex), declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]],
            declare_pass=True,
        )

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attacker_slot, status, kind FROM attacks
                WHERE match_id=%s AND turn_number=1 ORDER BY attacker_slot
                """,
                (match_id,),
            )
            rows = cur.fetchall()
            cur.execute(
                """
                SELECT s.step_index, s.side_a_slot FROM combat_steps s
                JOIN combat_contests c ON c.match_id=s.match_id AND c.contest_id=s.contest_id
                WHERE c.match_id=%s AND c.turn_number=1 ORDER BY s.step_index
                """,
                (match_id,),
            )
            steps = cur.fetchall()
        assert len(rows) == 2
        assert [int(r[0]) for r in rows] == sorted([auth1.slot, auth3.slot])
        assert all(r[2] == "occupied" for r in rows)
        assert all(r[1] == "repelled" for r in rows)  # both unassigned at window close
        # steps ordered by ascending slot regardless of declaration order
        assert [int(s[1]) for s in steps] == sorted([auth1.slot, auth3.slot])
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_contested_pair_both_assignments_resolve_with_losses(db_conn) -> None:
    """5.7: both sides submit per-pair assignments; winner occupies, loser dies."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=111),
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
        _place_troops(
            db_conn,
            match_id,
            auth1.slot,
            [("c_a", 1, 0)],
        )
        _place_troops(
            db_conn,
            match_id,
            auth2.slot,
            [("c_b", -1, 0)],
        )
        _inject_contested_pair_step(
            db_conn,
            match_id,
            turn=1,
            slot_a=auth1.slot,
            slot_b=auth2.slot,
            troops_a=[("c_a", 1, 0)],
            troops_b=[("c_b", -1, 0)],
            dice_a=[6],
            dice_b=[1],
        )

        # side b submits first: step still awaits side a
        res_b = combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_s2",
            slot=auth2.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        assert res_b["step_status"] == "awaiting_assignment"
        res_a = combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_s1",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        assert res_a["step_status"] == "resolved"

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT winner_slot, status FROM combat_contests
                WHERE match_id=%s AND contest_id='cst_c'
                """,
                (match_id,),
            )
            winner, status = cur.fetchone()
            cur.execute(
                "SELECT alive FROM troops WHERE match_id=%s AND troop_id='c_b'",
                (match_id,),
            )
            b_alive = cur.fetchone()[0]
            cur.execute(
                "SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='c_a'",
                (match_id,),
            )
            q, r, alive = cur.fetchone()
        assert status == "resolved"
        assert winner == auth1.slot
        assert b_alive is False
        assert alive is True and (int(q), int(r)) == (0, 0)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_contested_tie_produces_no_losses_and_repels_all(db_conn) -> None:
    """5.7: a tied contested pair eliminates no one; no sole survivor => repel all."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=112),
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
        _place_troops(db_conn, match_id, auth1.slot, [("c_a", 1, 0)])
        _place_troops(db_conn, match_id, auth2.slot, [("c_b", -1, 0)])
        _inject_contested_pair_step(
            db_conn,
            match_id,
            turn=1,
            slot_a=auth1.slot,
            slot_b=auth2.slot,
            troops_a=[("c_a", 1, 0)],
            troops_b=[("c_b", -1, 0)],
            dice_a=[3],
            dice_b=[3],
        )

        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_s1",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_s2",
            slot=auth2.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )

        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT winner_slot FROM combat_contests WHERE match_id=%s AND contest_id='cst_c'",
                (match_id,),
            )
            winner = cur.fetchone()[0]
            cur.execute(
                "SELECT outcome FROM combat_steps WHERE match_id=%s AND contest_id='cst_c'",
                (match_id,),
            )
            outcome = cur.fetchone()[0]
        assert winner is None
        assert outcome["losses_a"] == 0
        assert outcome["losses_b"] == 0
        after1 = svc.get_state(db_conn, match_id, auth1)
        after2 = svc.get_state(db_conn, match_id, auth2)
        assert _state_hex(after1, "c_a") == (1, 0)
        assert _state_hex(after2, "c_b") == (-1, 0)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_contested_forfeit_when_side_missing_at_window_close(db_conn) -> None:
    """5.7/5.9: a contested side without an assignment forfeits the pairing."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=113),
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
        _place_troops(db_conn, match_id, auth1.slot, [("c_a", 1, 0)])
        _place_troops(db_conn, match_id, auth2.slot, [("c_b", -1, 0)])
        _inject_contested_pair_step(
            db_conn,
            match_id,
            turn=1,
            slot_a=auth1.slot,
            slot_b=auth2.slot,
            troops_a=[("c_a", 1, 0)],
            troops_b=[("c_b", -1, 0)],
            dice_a=[2],
            dice_b=[5],
        )
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_s1",
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )

        # window close: side b never submitted => forfeits (loses its committed troop)
        combat_svc.resolve_pending_contests_for_turn(db_conn, match_id=match_id, turn=1)

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT winner_slot, status FROM combat_contests
                WHERE match_id=%s AND contest_id='cst_c'
                """,
                (match_id,),
            )
            winner, status = cur.fetchone()
            cur.execute(
                "SELECT status FROM combat_steps WHERE match_id=%s AND contest_id='cst_c'",
                (match_id,),
            )
            step_status = cur.fetchone()[0]
            cur.execute(
                "SELECT alive FROM troops WHERE match_id=%s AND troop_id='c_b'",
                (match_id,),
            )
            b_alive = cur.fetchone()[0]
        assert status == "resolved"
        assert step_status == "forfeited"
        assert winner == auth1.slot
        assert b_alive is False
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_occupied_sequence_defender_eliminated_mid_sequence(db_conn) -> None:
    """5.8: later sub-resolutions defend with troops present at that step."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    b3 = svc.register_bot(db_conn, name="b3")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=114, player_count=3),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        j3 = svc.join_match(db_conn, match_id, b3["bot_id"], b3["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
        auth3 = svc.authenticate_match_token(db_conn, match_id, j3["credentials"]["match_token"])
        svc.start_match(db_conn, match_id, auth1)

        # slot1: two attackers at (1,0); slot2: two defenders at (0,0);
        # slot3: two attackers at (-1,0)
        _place_troops(db_conn, match_id, auth1.slot, [("s1_a", 1, 0), ("s1_b", 1, 0)])
        _place_troops(db_conn, match_id, auth2.slot, [("s2_a", 0, 0), ("s2_b", 0, 0)])
        _place_troops(db_conn, match_id, auth3.slot, [("s3_a", -1, 0), ("s3_b", -1, 0)])
        with db_conn.cursor() as cur:
            cur.execute(
                """
                UPDATE hex_state SET owner_slot=%s, troop_count=2
                WHERE match_id=%s AND q=0 AND r=0
                """,
                (auth2.slot, match_id),
            )
        contest_id, atk1 = _inject_occupied_step(
            db_conn,
            match_id,
            turn=1,
            atk_slot=auth1.slot,
            def_slot=auth2.slot,
            atk_dice=[6, 6],
            def_dice=[1, 1],
            atk_troops=[("s1_a", 1, 0), ("s1_b", 1, 0)],
            contest_id="cst_seq",
            attack_id="atk_seq1",
        )
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO attacks (
                    match_id, turn_number, attack_id, attacker_slot, defender_slot,
                    target_q, target_r, kind, status, contest_id
                ) VALUES (%s,1,'atk_seq2',%s,%s,0,0,'occupied','awaiting_assignment',%s)
                """,
                (match_id, auth3.slot, auth2.slot, contest_id),
            )
            cur.execute(
                """
                INSERT INTO attack_troops (match_id, attack_id, troop_id, slot, origin_q, origin_r)
                VALUES (%s,'atk_seq2','s3_a',%s,-1,0), (%s,'atk_seq2','s3_b',%s,-1,0)
                """,
                (match_id, auth3.slot, match_id, auth3.slot),
            )

        # step 0: slot1 eliminates both defenders and occupies
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=atk1,
            slot=auth1.slot,
            pairs=[
                {"attacker_index": 0, "defender_index": 0},
                {"attacker_index": 1, "defender_index": 1},
            ],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT q, r FROM troops WHERE match_id=%s AND troop_id='s1_a'", (match_id,)
            )
            assert cur.fetchone() == (0, 0)
            cur.execute(
                "SELECT alive FROM troops WHERE match_id=%s AND troop_id='s2_a'",
                (match_id,),
            )
            assert cur.fetchone()[0] is False

        # step 1 materialized vs the NEW occupant (slot1 troops present)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT side_a_slot, side_b_slot, committed_a, committed_b
                FROM combat_steps WHERE match_id=%s AND contest_id='cst_seq' AND step_index=1
                """,
                (match_id,),
            )
            sa, sb, ca, cb = cur.fetchone()
        assert sa == auth3.slot
        assert sb == auth1.slot  # new occupant defends
        assert ca == 2
        assert cb == 2  # troops present at this sub-resolution

        # fix step-1 dice for a deterministic slot3 win, then submit
        with db_conn.cursor() as cur:
            cur.execute(
                """
                UPDATE combat_steps SET dice_a='[6,6]'::jsonb, dice_b='[1,1]'::jsonb
                WHERE match_id=%s AND contest_id='cst_seq' AND step_index=1
                """,
                (match_id,),
            )
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_seq2",
            slot=auth3.slot,
            pairs=[
                {"attacker_index": 0, "defender_index": 0},
                {"attacker_index": 1, "defender_index": 1},
            ],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT winner_slot FROM combat_contests
                WHERE match_id=%s AND contest_id='cst_seq'
                """,
                (match_id,),
            )
            winner = cur.fetchone()[0]
            cur.execute(
                "SELECT alive FROM troops WHERE match_id=%s AND troop_id='s1_a'",
                (match_id,),
            )
            s1_alive = cur.fetchone()[0]
            cur.execute(
                "SELECT q, r FROM troops WHERE match_id=%s AND troop_id='s3_a'", (match_id,)
            )
            s3_pos = cur.fetchone()
        assert winner == auth3.slot
        assert s1_alive is False
        assert s3_pos == (0, 0)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_window_stays_open_while_step_awaiting_assignment(db_conn) -> None:
    """4.7: pending combat step keeps the window open; resolution proceeds after assignment."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=115),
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

        actions1 = [
            {
                "type": "move",
                "troop_id": attacker["troop_id"],
                "to": {"q": defender_hex[0], "r": defender_hex[1]},
            }
        ] + [{"type": "defend", "troop_id": t["troop_id"]} for t in s1["troops"][1:]]
        actions2 = [{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]]
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=actions1
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=actions2
        )

        # all troops acted but the combat step awaits assignment: no resolution yet
        assert combat_svc.pending_steps_for_turn(db_conn, match_id, 1) is True
        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is False
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 1

        # submit the attacker's assignment: step resolves, then the turn advances
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT attack_id FROM attacks WHERE match_id=%s AND turn_number=1",
                (match_id,),
            )
            attack_id = cur.fetchone()[0]
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=str(attack_id),
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        assert combat_svc.pending_steps_for_turn(db_conn, match_id, 1) is False
        assert turn_svc.resolve_turn_if_ready(db_conn, match_id) is True
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2
        # attacker's step resolved deterministically: occupied the target, returned
        # to origin, or died on a lost comparison — never stuck mid-window
        after = svc.get_state(db_conn, match_id, auth1)
        pos = _state_hex(after, attacker["troop_id"])
        assert pos in (adj, defender_hex, None)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_all_pass_with_pending_step_resolves_early_with_forfeit(db_conn) -> None:
    """4.7: explicit all-pass ends the window early; pendings resolve by forfeit."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=116),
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
        _place_troops(db_conn, match_id, auth1.slot, [("c_a", 1, 0)])
        _place_troops(db_conn, match_id, auth2.slot, [("c_b", -1, 0)])
        _inject_contested_pair_step(
            db_conn,
            match_id,
            turn=1,
            slot_a=auth1.slot,
            slot_b=auth2.slot,
            troops_a=[("c_a", 1, 0)],
            troops_b=[("c_b", -1, 0)],
            dice_a=[2],
            dice_b=[5],
        )

        # everyone explicitly passes while the contested pair awaits assignments
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth1.slot, actions=[], declare_pass=True
        )
        # first pass alone: window open, step still pending, turn not resolved
        assert combat_svc.pending_steps_for_turn(db_conn, match_id, 1) is True
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 1
        # second explicit pass: all-pass ends the window early, resolving pendings
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot, actions=[], declare_pass=True
        )
        with db_conn.cursor() as cur:
            cur.execute("SELECT turn_number FROM matches WHERE match_id=%s", (match_id,))
            assert int(cur.fetchone()[0]) == 2
            cur.execute(
                """
                SELECT status, winner_slot FROM combat_contests
                WHERE match_id=%s AND contest_id='cst_c'
                """,
                (match_id,),
            )
            status, winner = cur.fetchone()
        # neither side submitted: both forfeit the pairing and die
        assert status == "resolved"
        assert winner is None
        after1 = svc.get_state(db_conn, match_id, auth1)
        after2 = svc.get_state(db_conn, match_id, auth2)
        assert _state_hex(after1, "c_a") is None
        assert _state_hex(after2, "c_b") is None
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_repelled_mid_sequence_next_attacker_faces_remaining_defenders(db_conn) -> None:
    """5.8: a repelled sub-resolution leaves defenders intact for later attackers."""
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    b3 = svc.register_bot(db_conn, name="b3")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=117, player_count=3),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        j3 = svc.join_match(db_conn, match_id, b3["bot_id"], b3["secret"])
        auth1 = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
        auth3 = svc.authenticate_match_token(db_conn, match_id, j3["credentials"]["match_token"])
        svc.start_match(db_conn, match_id, auth1)
        _place_troops(db_conn, match_id, auth1.slot, [("r1_a", 1, 0)])
        _place_troops(db_conn, match_id, auth2.slot, [("r2_a", 0, 0)])
        _place_troops(db_conn, match_id, auth3.slot, [("r3_a", -1, 0)])
        with db_conn.cursor() as cur:
            cur.execute(
                """
                UPDATE hex_state SET owner_slot=%s, troop_count=1
                WHERE match_id=%s AND q=0 AND r=0
                """,
                (auth2.slot, match_id),
            )
        contest_id, atk1 = _inject_occupied_step(
            db_conn,
            match_id,
            turn=1,
            atk_slot=auth1.slot,
            def_slot=auth2.slot,
            atk_dice=[1],
            def_dice=[6],
            atk_troops=[("r1_a", 1, 0)],
            contest_id="cst_rp",
            attack_id="atk_rp1",
        )
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO attacks (
                    match_id, turn_number, attack_id, attacker_slot, defender_slot,
                    target_q, target_r, kind, status, contest_id
                ) VALUES (%s,1,'atk_rp3',%s,%s,0,0,'occupied','awaiting_assignment',%s)
                """,
                (match_id, auth3.slot, auth2.slot, contest_id),
            )
            cur.execute(
                """
                INSERT INTO attack_troops (match_id, attack_id, troop_id, slot, origin_q, origin_r)
                VALUES (%s,'atk_rp3','r3_a',%s,-1,0)
                """,
                (match_id, auth3.slot),
            )

        # step 0: slot1 loses its pair (1 < 6) and is repelled — defender survives
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id=atk1,
            slot=auth1.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT alive FROM troops WHERE match_id=%s AND troop_id='r1_a'",
                (match_id,),
            )
            assert cur.fetchone()[0] is False
            cur.execute(
                "SELECT alive FROM troops WHERE match_id=%s AND troop_id='r2_a'",
                (match_id,),
            )
            assert cur.fetchone()[0] is True

        # step 1: slot3 now defends against the surviving defender
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT side_a_slot, side_b_slot, committed_b
                FROM combat_steps WHERE match_id=%s AND contest_id='cst_rp' AND step_index=1
                """,
                (match_id,),
            )
            sa, sb, cb = cur.fetchone()
        assert sa == auth3.slot
        assert sb == auth2.slot
        assert cb == 1

        with db_conn.cursor() as cur:
            cur.execute(
                """
                UPDATE combat_steps SET dice_a='[6]'::jsonb, dice_b='[1]'::jsonb
                WHERE match_id=%s AND contest_id='cst_rp' AND step_index=1
                """,
                (match_id,),
            )
        combat_svc.submit_assignment(
            db_conn,
            match_id=match_id,
            attack_id="atk_rp3",
            slot=auth3.slot,
            pairs=[{"attacker_index": 0, "defender_index": 0}],
        )
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT winner_slot FROM combat_contests
                WHERE match_id=%s AND contest_id='cst_rp'
                """,
                (match_id,),
            )
            winner = cur.fetchone()[0]
            cur.execute(
                "SELECT q, r FROM troops WHERE match_id=%s AND troop_id='r3_a'",
                (match_id,),
            )
            assert cur.fetchone() == (0, 0)
        assert winner == auth3.slot
    finally:
        _cleanup_match(db_conn, match_id)


def test_step_dice_derivation_is_deterministic_per_context() -> None:
    """5.11: per-step dice reproduce from seed+context; differ per step/side."""
    from uuid import uuid4

    mid = uuid4()
    a1 = combat_svc.roll_dice(1234, mid, 1, "cst_x", 0, "a", 3)
    a2 = combat_svc.roll_dice(1234, mid, 1, "cst_x", 0, "a", 3)
    b1 = combat_svc.roll_dice(1234, mid, 1, "cst_x", 0, "b", 3)
    a_step1 = combat_svc.roll_dice(1234, mid, 1, "cst_x", 1, "a", 3)
    other_seed = combat_svc.roll_dice(99, mid, 1, "cst_x", 0, "a", 3)
    assert a1 == a2
    assert a1 != b1
    assert a1 != a_step1
    assert a1 != other_seed
    assert all(1 <= v <= 6 for v in a1)
