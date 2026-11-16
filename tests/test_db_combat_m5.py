"""DB-backed integration tests for M5 combat basics."""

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


def _create_req(*, seed: int = 99, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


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

        # place attacker adjacent to defender hex (controlled setup)
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT n.q, n.r
                FROM (
                  VALUES
                    (%s,%s+1),(%s,%s-1),(%s+1,%s),(%s-1,%s),(%s+1,%s-1),(%s-1,%s+1)
                ) AS n(q,r)
                JOIN match_hex_terrain t ON t.match_id=%s AND t.q=n.q AND t.r=n.r
                WHERE (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
                  AND NOT (n.q=%s AND n.r=%s)
                LIMIT 1
                """,
                (
                    defender_hex[0], defender_hex[1], defender_hex[0], defender_hex[1],
                    defender_hex[0], defender_hex[1], defender_hex[0], defender_hex[1],
                    defender_hex[0], defender_hex[1], defender_hex[0], defender_hex[1],
                    match_id, defender_hex[0], defender_hex[1],
                ),
            )
            row = cur.fetchone()
        assert row is not None
        adj = (int(row[0]), int(row[1]))
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (adj[0], adj[1], match_id, attacker["troop_id"]),
            )

        # declare attack move into defender-occupied hex; all others defend/pass for early resolve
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

        # attack should have been created and auto-resolved as repelled (no assignment)
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT attack_id, status, kind FROM attacks WHERE match_id=%s AND turn_number=1",
                (match_id,),
            )
            attacks = cur.fetchall()
        assert attacks, "expected an attack record"
        attack_id, status, kind = attacks[0]
        assert kind == "occupied"
        assert status in ("resolved", "repelled")

        # unassigned => repelled, attacker returns to origin (adj)
        after = svc.get_state(db_conn, match_id, auth1)
        by_id = {t["troop_id"]: t for t in after["troops"]}
        pos = by_id[attacker["troop_id"]]["hex"]
        assert (pos["q"], pos["r"]) == adj

        # dice rows exist (server-rolled)
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM attack_dice WHERE match_id=%s AND attack_id=%s",
                (match_id, attack_id),
            )
            row = cur.fetchone()
        assert row and int(row[0]) > 0
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_contested_entry_creates_contested_attacks_and_repels_unassigned(db_conn) -> None:
    """Two players entering same empty hex create contested attacks; unassigned => repelled."""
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

        # pick a passable empty target and adjacent hexes for both attackers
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
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT n.q, n.r
                    FROM (
                      VALUES (%s,%s+1),(%s,%s-1),(%s+1,%s),(%s-1,%s),(%s+1,%s-1),(%s-1,%s+1)
                    ) AS n(q,r)
                    JOIN match_hex_terrain t ON t.match_id=%s AND t.q=n.q AND t.r=n.r
                    WHERE (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
                    """,
                    (tq, tr, tq, tr, tq, tr, tq, tr, tq, tr, tq, tr, match_id),
                )
                nbs = [
                    (int(r[0]), int(r[1]))
                    for r in cur.fetchall()
                    if (int(r[0]), int(r[1])) != (tq, tr)
                ]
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
                SELECT attack_id, status, kind, attacker_slot
                FROM attacks
                WHERE match_id=%s AND turn_number=1
                ORDER BY attacker_slot
                """,
                (match_id,),
            )
            attacks = cur.fetchall()
        assert len(attacks) == 2
        assert all(r[2] == "contested" for r in attacks)
        assert all(r[1] in ("resolved", "repelled") for r in attacks)

        after1 = svc.get_state(db_conn, match_id, auth1)
        after2 = svc.get_state(db_conn, match_id, auth2)
        pos1 = next(t for t in after1["troops"] if t["troop_id"] == t1)["hex"]
        pos2 = next(t for t in after2["troops"] if t["troop_id"] == t2)["hex"]
        # unassigned contested attacks repelled => return to origins
        assert (pos1["q"], pos1["r"]) == adj1
        assert (pos2["q"], pos2["r"]) == adj2
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_three_way_contested_unassigned_repels_all(db_conn) -> None:
    """5.7 subset: 3-way contested entry with no resolved pair losses repels all."""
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
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT n.q, n.r
                    FROM (
                      VALUES (%s,%s+1),(%s,%s-1),(%s+1,%s),(%s-1,%s),(%s+1,%s-1),(%s-1,%s+1)
                    ) AS n(q,r)
                    JOIN match_hex_terrain t ON t.match_id=%s AND t.q=n.q AND t.r=n.r
                    WHERE (t.terrain IN ('land','city') OR (t.terrain='water' AND t.is_ford))
                    """,
                    (tq, tr, tq, tr, tq, tr, tq, tr, tq, tr, tq, tr, match_id),
                )
                nbs = [
                    (int(r[0]), int(r[1]))
                    for r in cur.fetchall()
                    if (int(r[0]), int(r[1])) != (tq, tr)
                ]
            uniq = []
            for n in nbs:
                if n not in uniq:
                    uniq.append(n)
            if len(uniq) >= 3:
                target = (tq, tr)
                adjs = uniq[:3]
                break
        assert target and len(adjs) == 3

        for tid, pos in zip(troop_ids, adjs, strict=True):
            with db_conn.cursor() as cur:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (pos[0], pos[1], match_id, tid),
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
                SELECT kind, status FROM attacks
                WHERE match_id=%s AND turn_number=1
                ORDER BY attacker_slot
                """,
                (match_id,),
            )
            attacks = cur.fetchall()
        assert len(attacks) == 3
        assert all(r[0] == "contested" for r in attacks)
        assert all(r[1] in ("resolved", "repelled") for r in attacks)

        for i, auth in enumerate(auths):
            after = svc.get_state(db_conn, match_id, auth)
            pos = next(t for t in after["troops"] if t["troop_id"] == troop_ids[i])["hex"]
            assert (pos["q"], pos["r"]) == adjs[i]
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_entrenchment_bonus_applied_in_resolve_attack_simple(db_conn) -> None:
    """Direct combat resolution applies +1 defense bonus (capped at 6) when entrenched."""
    from mountain_wars.services import combat as combat_svc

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

        # place 1 attacker adjacent-origin context and 1 defender in target (0,0)
        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE hex_state SET owner_slot=NULL, troop_count=0 WHERE match_id=%s",
                (match_id,),
            )
            cur.execute(
                "UPDATE troops SET alive=FALSE WHERE match_id=%s",
                (match_id,),
            )
            cur.execute(
                """
                INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                VALUES (%s,%s,%s,%s,%s,TRUE,1), (%s,%s,%s,%s,%s,TRUE,1)
                """,
                (
                    match_id, "atk_t", auth1.slot, 1, 0,
                    match_id, "def_t", auth2.slot, 0, 0,
                ),
            )
            cur.execute(
                """
                UPDATE hex_state SET owner_slot=%s, troop_count=1
                WHERE match_id=%s AND q=0 AND r=0
                """,
                (auth2.slot, match_id),
            )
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

        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO attacks (
                        match_id, turn_number, attack_id, attacker_slot, defender_slot,
                        target_q, target_r, kind, status
                    ) VALUES (%s,1,'atk_test',%s,%s,0,0,'occupied','assigned')
                    """,
                    (match_id, auth1.slot, auth2.slot),
                )
                cur.execute(
                    """
                    INSERT INTO attack_troops (
                        match_id, attack_id, troop_id, slot, origin_q, origin_r
                    )
                    VALUES (%s,'atk_test','atk_t',%s,1,0)
                    """,
                    (match_id, auth1.slot),
                )
                # 5 vs 5 => tie (defender wins); entrenched still defender-favored here
                cur.execute(
                    """
                    INSERT INTO attack_dice (match_id, attack_id, side, die_index, value)
                    VALUES (%s,'atk_test','attacker',0,5), (%s,'atk_test','defender',0,5)
                    """,
                    (match_id, match_id),
                )
                cur.execute(
                    """
                    INSERT INTO attack_pairs (match_id, attack_id, attacker_index, defender_index)
                    VALUES (%s,'atk_test',0,0)
                    """,
                    (match_id,),
                )

        result = combat_svc.resolve_attack_simple(
            db_conn, match_id=match_id, attack_id="atk_test", turn=1
        )
        assert result["entrenched"] is True
        assert result["success"] is False
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='atk_t'",
                (match_id,),
            )
            row = cur.fetchone()
        assert row is not None
        q, r, alive = int(row[0]), int(row[1]), bool(row[2])
        # attacker lost pair and should return to origin (1,0)
        assert alive is False or (q, r) == (1, 0)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_multiple_attackers_on_occupied_hex_resolve_in_slot_order(db_conn) -> None:
    """Multiple attacker slots create attacks resolved in deterministic slot order (5.8 subset)."""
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

        # find two passable adjacent hexes for attackers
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
                    def_hex[0], def_hex[1], def_hex[0], def_hex[1],
                    def_hex[0], def_hex[1], def_hex[0], def_hex[1],
                    def_hex[0], def_hex[1], def_hex[0], def_hex[1],
                    match_id, def_hex[0], def_hex[1],
                ),
            )
            nbs = [(int(r[0]), int(r[1])) for r in cur.fetchall()]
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
            db_conn, match_id=match_id, slot=auth1.slot,
            actions=acts_for(s1, a1, def_hex), declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth2.slot,
            actions=[{"type": "defend", "troop_id": t["troop_id"]} for t in s2["troops"]],
            declare_pass=True,
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_id, slot=auth3.slot,
            actions=acts_for(s3, a3, def_hex), declare_pass=True,
        )

        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT attack_id, attacker_slot, status, kind
                FROM attacks
                WHERE match_id=%s AND turn_number=1
                ORDER BY attacker_slot, attack_id
                """,
                (match_id,),
            )
            rows = cur.fetchall()
        assert len(rows) == 2
        assert [int(r[1]) for r in rows] == sorted([auth1.slot, auth3.slot])
        assert all(r[3] == "occupied" for r in rows)
        assert all(r[2] in ("resolved", "repelled") for r in rows)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_pooled_attack_rolls_one_die_per_attacking_troop(db_conn) -> None:
    """5.1/5.2: pooled move into target creates one attack with dice per troop."""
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
                LIMIT 1
                """,
                (
                    def_hex[0], def_hex[1], def_hex[0], def_hex[1],
                    def_hex[0], def_hex[1], def_hex[0], def_hex[1],
                    def_hex[0], def_hex[1], def_hex[0], def_hex[1],
                    match_id, def_hex[0], def_hex[1],
                ),
            )
            row = cur.fetchone()
        assert row is not None
        adj = (int(row[0]), int(row[1]))
        # add 2 extra troops to create a 5-troop pooled attack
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
                "SELECT attack_id FROM attacks WHERE match_id=%s AND turn_number=1",
                (match_id,),
            )
            rows = cur.fetchall()
        assert len(rows) == 1
        attack_id = rows[0][0]
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM attack_dice
                WHERE match_id=%s AND attack_id=%s AND side='attacker'
                """,
                (match_id, attack_id),
            )
            atk_count = int(cur.fetchone()[0])
            cur.execute(
                """
                SELECT COUNT(*)
                FROM attack_dice
                WHERE match_id=%s AND attack_id=%s AND side='defender'
                """,
                (match_id, attack_id),
            )
            def_count = int(cur.fetchone()[0])
        assert atk_count == 5
        assert def_count == len(s2["troops"])
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_assignment_rejects_die_values_and_non_injective_pairs(db_conn) -> None:
    """5.4: assignment must not contain die values and must be injective."""
    from mountain_wars.services import combat as combat_svc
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

        # direct attack/dice rows for validation-focused test
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO attacks (
                    match_id, turn_number, attack_id, attacker_slot, defender_slot,
                    target_q, target_r, kind, status
                ) VALUES (%s,1,'atk_val',%s,%s,0,0,'occupied','awaiting_assignment')
                """,
                (match_id, auth1.slot, auth2.slot),
            )
            cur.execute(
                """
                INSERT INTO attack_dice (match_id, attack_id, side, die_index, value)
                VALUES (%s,'atk_val','attacker',0,6),
                       (%s,'atk_val','attacker',1,5),
                       (%s,'atk_val','defender',0,4)
                """,
                (match_id, match_id, match_id),
            )

        with pytest.raises(ServiceError) as ei:
            combat_svc.submit_assignment(
                db_conn,
                match_id=match_id,
                attack_id="atk_val",
                slot=auth1.slot,
                pairs=[{"attacker_index": 0, "defender_index": 0, "value": 6}],
            )
        assert ei.value.code == "invalid_assignment"

        with pytest.raises(ServiceError) as ei2:
            combat_svc.submit_assignment(
                db_conn,
                match_id=match_id,
                attack_id="atk_val",
                slot=auth1.slot,
                pairs=[
                    {"attacker_index": 0, "defender_index": 0},
                    {"attacker_index": 1, "defender_index": 0},
                ],
            )
        assert ei2.value.code == "invalid_assignment"
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_entrenchment_tenure_resets_on_capture(db_conn) -> None:
    """5.10 subset: losing control clears defender tenure for captured hex."""
    from mountain_wars.services import combat as combat_svc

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

        with db_conn.cursor() as cur:
            cur.execute(
                "UPDATE hex_state SET owner_slot=NULL, troop_count=0 WHERE match_id=%s",
                (match_id,),
            )
            cur.execute("UPDATE troops SET alive=FALSE WHERE match_id=%s", (match_id,))
            cur.execute(
                """
                INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                VALUES (%s,%s,%s,%s,%s,TRUE,1), (%s,%s,%s,%s,%s,TRUE,1)
                """,
                (
                    match_id, "atk_t", auth1.slot, 1, 0,
                    match_id, "def_t", auth2.slot, 0, 0,
                ),
            )
            cur.execute(
                """
                UPDATE hex_state SET owner_slot=%s, troop_count=1
                WHERE match_id=%s AND q=0 AND r=0
                """,
                (auth2.slot, match_id),
            )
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
            cur.execute(
                """
                INSERT INTO attacks (
                    match_id, turn_number, attack_id, attacker_slot, defender_slot,
                    target_q, target_r, kind, status
                ) VALUES (%s,1,'atk_cap',%s,%s,0,0,'occupied','assigned')
                """,
                (match_id, auth1.slot, auth2.slot),
            )
            cur.execute(
                """
                INSERT INTO attack_troops (
                    match_id, attack_id, troop_id, slot, origin_q, origin_r
                ) VALUES (%s,'atk_cap','atk_t',%s,1,0)
                """,
                (match_id, auth1.slot),
            )
            # attacker 6 vs defender 1 => attacker wins and captures
            cur.execute(
                """
                INSERT INTO attack_dice (match_id, attack_id, side, die_index, value)
                VALUES (%s,'atk_cap','attacker',0,6), (%s,'atk_cap','defender',0,1)
                """,
                (match_id, match_id),
            )
            cur.execute(
                """
                INSERT INTO attack_pairs (match_id, attack_id, attacker_index, defender_index)
                VALUES (%s,'atk_cap',0,0)
                """,
                (match_id,),
            )

        result = combat_svc.resolve_attack_simple(
            db_conn, match_id=match_id, attack_id="atk_cap", turn=1
        )
        assert result["success"] is True
        # reconcile affected hexes as turn resolution would
        from mountain_wars.services import turns as turn_svc_mod

        turn_svc_mod._reconcile_hex_control(db_conn, match_id, 1, [[0, 0], [1, 0]])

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
        # new controller tenure should start at capture/turn context (turn 1)
        assert len(rows) == 1
        assert int(rows[0][0]) == auth1.slot
        assert int(rows[0][1]) == 1
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_occupied_attack_success_and_failure_outcomes(db_conn) -> None:
    """5.6: success occupies with survivors; failure/repel returns survivors to origin."""
    from mountain_wars.services import combat as combat_svc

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

        def setup_one_on_one(atk_val: int, def_val: int, attack_id: str):
            with db_conn.cursor() as cur:
                cur.execute("DELETE FROM attack_pairs WHERE match_id=%s", (match_id,))
                cur.execute("DELETE FROM attack_dice WHERE match_id=%s", (match_id,))
                cur.execute("DELETE FROM attack_troops WHERE match_id=%s", (match_id,))
                cur.execute("DELETE FROM attacks WHERE match_id=%s", (match_id,))
                cur.execute("DELETE FROM entrenchment_tenure WHERE match_id=%s", (match_id,))
                cur.execute(
                    "UPDATE hex_state SET owner_slot=NULL, troop_count=0 WHERE match_id=%s",
                    (match_id,),
                )
                cur.execute("DELETE FROM troops WHERE match_id=%s", (match_id,))
                cur.execute(
                    """
                    INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                    VALUES (%s,'atk_t',%s,1,0,TRUE,1), (%s,'def_t',%s,0,0,TRUE,1)
                    """,
                    (match_id, auth1.slot, match_id, auth2.slot),
                )
                cur.execute(
                    """
                    UPDATE hex_state SET owner_slot=%s, troop_count=1
                    WHERE match_id=%s AND q=0 AND r=0
                    """,
                    (auth2.slot, match_id),
                )
                cur.execute(
                    """
                    INSERT INTO attacks (
                        match_id, turn_number, attack_id, attacker_slot, defender_slot,
                        target_q, target_r, kind, status
                    ) VALUES (%s,1,%s,%s,%s,0,0,'occupied','assigned')
                    """,
                    (match_id, attack_id, auth1.slot, auth2.slot),
                )
                cur.execute(
                    """
                    INSERT INTO attack_troops (
                        match_id, attack_id, troop_id, slot, origin_q, origin_r
                    ) VALUES (%s,%s,'atk_t',%s,1,0)
                    """,
                    (match_id, attack_id, auth1.slot),
                )
                cur.execute(
                    """
                    INSERT INTO attack_dice (match_id, attack_id, side, die_index, value)
                    VALUES (%s,%s,'attacker',0,%s), (%s,%s,'defender',0,%s)
                    """,
                    (match_id, attack_id, atk_val, match_id, attack_id, def_val),
                )
                cur.execute(
                    """
                    INSERT INTO attack_pairs (match_id, attack_id, attacker_index, defender_index)
                    VALUES (%s,%s,0,0)
                    """,
                    (match_id, attack_id),
                )

        # failure: defender wins tie => attacker returns to origin
        setup_one_on_one(4, 4, "atk_fail")
        result_fail = combat_svc.resolve_attack_simple(
            db_conn, match_id=match_id, attack_id="atk_fail", turn=1
        )
        assert result_fail["success"] is False
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='atk_t'",
                (match_id,),
            )
            row = cur.fetchone()
        assert row is not None and (int(row[0]), int(row[1])) == (1, 0)

        # success: attacker higher => occupies target with survivor
        setup_one_on_one(6, 1, "atk_win")
        result_win = combat_svc.resolve_attack_simple(
            db_conn, match_id=match_id, attack_id="atk_win", turn=1
        )
        assert result_win["success"] is True
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT q, r, alive FROM troops WHERE match_id=%s AND troop_id='atk_t'",
                (match_id,),
            )
            row = cur.fetchone()
        assert row is not None and bool(row[2]) is True and (int(row[0]), int(row[1])) == (0, 0)
    finally:
        _cleanup_match(db_conn, match_id)
