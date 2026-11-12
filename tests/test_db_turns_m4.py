"""DB-backed integration tests for M4 basics (actions, visibility)."""

from __future__ import annotations

from uuid import UUID

import pytest

from mountain_wars.db.migrate import apply_migrations
from mountain_wars.services import matches as svc
from mountain_wars.services import turns as turn_svc


def _cleanup_match(conn, match_id: UUID) -> None:
    for table in [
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
