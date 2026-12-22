"""DB-backed metamorphic tests.

These assert relations between service responses (not fixed full oracles).
"""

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


def _create_req(*, seed: int = 91, radius: int = 5, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


def _new_match(db_conn, *, seed: int = 91, radius: int = 5):
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=seed, radius=radius),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
    auth1 = svc.authenticate_match_token(db_conn, match_id, created["credentials"]["match_token"])
    auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
    svc.start_match(db_conn, match_id, auth1)
    return match_id, auth1, auth2


def _hex_map(resp: dict) -> dict[tuple[int, int], dict]:
    return {(int(h["hex"]["q"]), int(h["hex"]["r"])): h for h in resp["hexes"]}


def _full_window(db_conn, match_id: UUID, radius: int = 5) -> dict[tuple[int, int], dict]:
    return _hex_map(
        svc.get_map_window(
            db_conn, match_id, q_min=-radius, q_max=radius, r_min=-radius, r_max=radius
        )
    )


@pytest.mark.db
def test_get_map_window_small_is_subset_of_large(db_conn) -> None:
    match_id, _a1, _a2 = _new_match(db_conn, seed=91, radius=5)
    try:
        small = svc.get_map_window(db_conn, match_id, q_min=-1, q_max=1, r_min=-1, r_max=1)
        large = svc.get_map_window(db_conn, match_id, q_min=-3, q_max=3, r_min=-3, r_max=3)

        small_map = _hex_map(small)
        large_map = _hex_map(large)

        # Metamorphic: expanding window never removes hexes.
        assert set(small_map.keys()).issubset(set(large_map.keys()))

        # Metamorphic: large window filtered to small bounds equals small window.
        filtered = {
            k: v
            for k, v in large_map.items()
            if -1 <= k[0] <= 1 and -1 <= k[1] <= 1
        }
        assert filtered.keys() == small_map.keys()
        for k in small_map:
            assert small_map[k] == filtered[k]
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_get_map_window_overlapping_windows_agree(db_conn) -> None:
    match_id, _a1, _a2 = _new_match(db_conn, seed=92, radius=5)
    try:
        a = _hex_map(svc.get_map_window(db_conn, match_id, q_min=-2, q_max=1, r_min=-2, r_max=1))
        b = _hex_map(svc.get_map_window(db_conn, match_id, q_min=0, q_max=3, r_min=0, r_max=3))

        overlap_keys = set(a.keys()) & set(b.keys())
        assert overlap_keys  # sanity: windows actually overlap
        # Metamorphic: shared coordinates return identical hex payloads.
        for k in overlap_keys:
            assert a[k] == b[k]
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_get_map_window_respects_bounds_and_rectangle(db_conn) -> None:
    match_id, _a1, _a2 = _new_match(db_conn, seed=93, radius=4)
    try:
        q_min, q_max, r_min, r_max = -10, 10, -10, 10  # extends beyond radius
        resp = svc.get_map_window(
            db_conn, match_id, q_min=q_min, q_max=q_max, r_min=r_min, r_max=r_max
        )
        got = _hex_map(resp)

        # All returned coords are inside requested rectangle.
        assert all(q_min <= q <= q_max and r_min <= r <= r_max for q, r in got)

        # All returned coords are in-bounds for radius 4 (service clips to bounds).
        for q, r in got:
            assert max(abs(q), abs(r), abs(q + r)) <= 4

        # Metamorphic: requesting the exact same window again yields same result.
        resp2 = svc.get_map_window(
            db_conn, match_id, q_min=q_min, q_max=q_max, r_min=r_min, r_max=r_max
        )
        assert _hex_map(resp2) == got
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_fog_state_is_projection_of_god_view(db_conn) -> None:
    """Player visible state is a projection of god-view map data (no leaks)."""
    match_id, auth1, auth2 = _new_match(db_conn, seed=91, radius=5)
    try:
        god = _full_window(db_conn, match_id, radius=5)
        state = svc.get_state(db_conn, match_id, auth1)
        visible = {(int(h["hex"]["q"]), int(h["hex"]["r"])): h for h in state["visible_hexes"]}

        # Every visible hex exists in god view and common fields match.
        for coord, vh in visible.items():
            assert coord in god
            gh = god[coord]
            assert vh["terrain"] == gh["terrain"]
            assert vh.get("owner_player_id") == gh.get("owner_player_id")
            assert vh.get("capital_player_id") == gh.get("capital_player_id")
            # Occupant player/count must match god view for visible hexes.
            v_occ = {(o["player_id"], o["count"]) for o in vh.get("occupants", [])}
            g_occ = {(o["player_id"], o["count"]) for o in gh.get("occupants", [])}
            assert v_occ == g_occ
            # Metamorphic/security: enemy troop_ids are not exposed in player state.
            for o in vh.get("occupants", []):
                if o["player_id"] != state["player_id"]:
                    assert "troop_ids" not in o
                else:
                    assert "troop_ids" in o

        # Own troops are always present in state and lie on visible/known coords.
        for t in state["troops"]:
            coord = (int(t["hex"]["q"]), int(t["hex"]["r"]))
            assert coord in visible

        # No phantom own troop: every own troop in god view appears in state troops.
        own_pid = state["player_id"]
        god_own = []
        for coord, gh in god.items():
            for o in gh.get("occupants", []):
                if o["player_id"] == own_pid:
                    for tid in o.get("troop_ids", []):
                        god_own.append((tid, coord))
        state_own = [
            (t["troop_id"], (int(t["hex"]["q"]), int(t["hex"]["r"]))) for t in state["troops"]
        ]
        assert sorted(god_own) == sorted(state_own)
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_look_vs_defend_preserves_authoritative_state(db_conn) -> None:
    """Look changes visibility only; authoritative world state is identical to defend."""
    match_a, a1, a2 = _new_match(db_conn, seed=777, radius=5)
    match_b, b1, b2 = _new_match(db_conn, seed=777, radius=5)
    try:
        # Control: both players defend all starting troops, pass.
        # Variant: player 1 uses 'look' for first troop, defend others.
        state_a = svc.get_state(db_conn, match_a, a1)
        troop_ids = sorted(t["troop_id"] for t in state_a["troops"])
        assert troop_ids  # sanity

        actions_look = [{"type": "look", "troop_id": troop_ids[0]}] + [
            {"type": "defend", "troop_id": tid} for tid in troop_ids[1:]
        ]
        actions_defend = [{"type": "defend", "troop_id": tid} for tid in troop_ids]

        turn_svc.submit_actions(
            db_conn, match_id=match_a, slot=a1.slot, actions=actions_look, declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_a, slot=a2.slot, actions=[], declare_pass=True
        )

        turn_svc.submit_actions(
            db_conn, match_id=match_b, slot=b1.slot, actions=actions_defend, declare_pass=True
        )
        turn_svc.submit_actions(
            db_conn, match_id=match_b, slot=b2.slot, actions=[], declare_pass=True
        )

        # Authoritative/god-view state must be identical.
        god_a = _full_window(db_conn, match_a, radius=5)
        god_b = _full_window(db_conn, match_b, radius=5)
        assert god_a == god_b

        # Own troop authoritative positions also identical.
        sa = svc.get_state(db_conn, match_a, a1)
        sb = svc.get_state(db_conn, match_b, b1)
        troops_a = sorted((t["troop_id"], t["hex"]["q"], t["hex"]["r"]) for t in sa["troops"])
        troops_b = sorted((t["troop_id"], t["hex"]["q"], t["hex"]["r"]) for t in sb["troops"])
        assert troops_a == troops_b

        # Metamorphic difference: look may grant extra visibility (distance 2) vs defend.
        vis_a = {(h["hex"]["q"], h["hex"]["r"]) for h in sa["visible_hexes"]}
        vis_b = {(h["hex"]["q"], h["hex"]["r"]) for h in sb["visible_hexes"]}
        assert vis_b.issubset(vis_a)
    finally:
        _cleanup_match(db_conn, match_a)
        _cleanup_match(db_conn, match_b)

@pytest.mark.db
def test_replay_deterministic_for_same_seed_and_actions(db_conn) -> None:
    """Same seed + same scripted action transcript => identical replay and state."""
    match_a, a1, a2 = _new_match(db_conn, seed=2024, radius=5)
    match_b, b1, b2 = _new_match(db_conn, seed=2024, radius=5)
    try:
        for _turn in range(2):
            for (mid, auth1, auth2) in ((match_a, a1, a2), (match_b, b1, b2)):
                st = svc.get_state(db_conn, mid, auth1)
                troop_ids = sorted(t["troop_id"] for t in st["troops"])
                actions = [{"type": "defend", "troop_id": tid} for tid in troop_ids]
                turn_svc.submit_actions(
                    db_conn, match_id=mid, slot=auth1.slot, actions=actions, declare_pass=True
                )
                turn_svc.submit_actions(
                    db_conn, match_id=mid, slot=auth2.slot, actions=[], declare_pass=True
                )

        rep_a = svc.get_replay(db_conn, match_a)
        rep_b = svc.get_replay(db_conn, match_b)

        # Compare deterministic replay content (ignore match_id/world_definition_ref identity).
        for key in ("state", "result", "end_reason", "winner_player_id", "initial_seed"):
            assert rep_a[key] == rep_b[key]
        assert rep_a["turns"] == rep_b["turns"]

        # Authoritative state also identical.
        assert _full_window(db_conn, match_a, radius=5) == _full_window(db_conn, match_b, radius=5)
    finally:
        _cleanup_match(db_conn, match_a)
        _cleanup_match(db_conn, match_b)
