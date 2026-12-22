"""Generated/seeded action-sequence metamorphic tests (test-hardening 1.x spirit).

Uses seeded random valid action selection (deterministic per seed) over small DB
matches to exercise invariants across many sequences.
"""

from __future__ import annotations

import random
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


def _create_req(*, seed: int, radius: int = 4, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


def _new_match(db_conn, *, seed: int, radius: int = 4, stp: int = 3):
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(seed=seed, radius=radius, stp=stp),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    j2 = svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
    auth1 = svc.authenticate_match_token(db_conn, match_id, created["credentials"]["match_token"])
    auth2 = svc.authenticate_match_token(db_conn, match_id, j2["credentials"]["match_token"])
    svc.start_match(db_conn, match_id, auth1)
    return match_id, auth1, auth2


def _passable_neighbors(db_conn, match_id: UUID, q: int, r: int) -> list[tuple[int, int]]:
    # Six axial neighbors; passable = land/city or water ford.
    deltas = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]
    out: list[tuple[int, int]] = []
    for dq, dr in deltas:
        nq, nr = q + dq, r + dr
        with db_conn.cursor() as cur:
            cur.execute(
                """
                SELECT terrain, is_ford FROM match_hex_terrain
                WHERE match_id=%s AND q=%s AND r=%s
                """,
                (match_id, nq, nr),
            )
            row = cur.fetchone()
        if row is None:
            continue
        terrain, is_ford = row[0], bool(row[1])
        if terrain in ("land", "city") or (terrain == "water" and is_ford):
            out.append((nq, nr))
    return out


def _random_valid_actions(db_conn, match_id: UUID, state: dict, rng: random.Random) -> list[dict]:
    actions: list[dict] = []
    for t in sorted(state["troops"], key=lambda x: x["troop_id"]):
        tid = t["troop_id"]
        q, r = int(t["hex"]["q"]), int(t["hex"]["r"])
        choice = rng.choice(["defend", "look", "move", "defend"])
        if choice == "look":
            actions.append({"type": "look", "troop_id": tid})
        elif choice == "move":
            nbrs = _passable_neighbors(db_conn, match_id, q, r)
            if nbrs:
                nq, nr = rng.choice(nbrs)
                actions.append({"type": "move", "troop_id": tid, "to": {"q": nq, "r": nr}})
            else:
                actions.append({"type": "defend", "troop_id": tid})
        else:
            actions.append({"type": "defend", "troop_id": tid})
    return actions


def _assert_state_invariants(db_conn, match_id: UUID, auth1, auth2, radius: int) -> None:
    # God-view/map bounds invariant
    resp = svc.get_map_window(
        db_conn, match_id, q_min=-radius, q_max=radius, r_min=-radius, r_max=radius
    )
    for h in resp["hexes"]:
        q, r = int(h["hex"]["q"]), int(h["hex"]["r"])
        assert max(abs(q), abs(r), abs(q + r)) <= radius
        for occ in h.get("occupants", []):
            assert int(occ["count"]) >= 0
            assert int(occ["count"]) == len(occ.get("troop_ids", []))
    # Player states have no negative/phantom own troop counts and are in bounds.
    for auth in (auth1, auth2):
        st = svc.get_state(db_conn, match_id, auth)
        assert isinstance(st["troops"], list)
        for t in st["troops"]:
            q, r = int(t["hex"]["q"]), int(t["hex"]["r"])
            assert max(abs(q), abs(r), abs(q + r)) <= radius
        # visible hex coords in bounds
        for h in st.get("visible_hexes", []):
            q, r = int(h["hex"]["q"]), int(h["hex"]["r"])
            assert max(abs(q), abs(r), abs(q + r)) <= radius


@pytest.mark.db
def test_seeded_random_action_sequences_preserve_invariants(db_conn) -> None:
    """Generated (seeded) valid action sequences keep state valid and resolvable."""
    # Small maps/sequences to keep runtime bounded; each seed is a generated sequence.
    for seed in range(5):
        match_id, auth1, auth2 = _new_match(db_conn, seed=100 + seed, radius=4, stp=3)
        rng = random.Random(1000 + seed)
        try:
            for _ in range(4):
                with db_conn.cursor() as cur:
                    cur.execute("SELECT state FROM matches WHERE match_id=%s", (match_id,))
                    row = cur.fetchone()
                if row is None or row[0] != "ACTIVE":
                    break
                s1 = svc.get_state(db_conn, match_id, auth1)
                s2 = svc.get_state(db_conn, match_id, auth2)
                a1 = _random_valid_actions(db_conn, match_id, s1, rng)
                a2 = _random_valid_actions(db_conn, match_id, s2, rng)
                # Metamorphic/validity: one action per troop.
                assert len(a1) == len(s1["troops"])
                assert len(a2) == len(s2["troops"])
                turn_svc.submit_actions(
                    db_conn, match_id=match_id, slot=auth1.slot, actions=a1, declare_pass=True
                )
                turn_svc.submit_actions(
                    db_conn, match_id=match_id, slot=auth2.slot, actions=a2, declare_pass=True
                )
                _assert_state_invariants(db_conn, match_id, auth1, auth2, radius=4)
            # Replay remains readable for ACTIVE/FINISHED matches.
            rep = svc.get_replay(db_conn, match_id)
            assert rep["initial_seed"] == 100 + seed
            assert isinstance(rep["turns"], list)
        finally:
            _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_empty_pass_sequence_is_deterministic(db_conn) -> None:
    """Metamorphic: same seed + same empty-pass transcript => identical outcome."""
    match_a, a1, a2 = _new_match(db_conn, seed=303, radius=4, stp=3)
    match_b, b1, b2 = _new_match(db_conn, seed=303, radius=4, stp=3)
    try:
        for _ in range(2):
            for (mid, auth1, auth2) in ((match_a, a1, a2), (match_b, b1, b2)):
                turn_svc.submit_actions(
                    db_conn, match_id=mid, slot=auth1.slot, actions=[], declare_pass=True
                )
                turn_svc.submit_actions(
                    db_conn, match_id=mid, slot=auth2.slot, actions=[], declare_pass=True
                )

        rep_a = svc.get_replay(db_conn, match_a)
        rep_b = svc.get_replay(db_conn, match_b)
        assert rep_a["turns"] == rep_b["turns"]
        assert _full_window_match(db_conn, match_a, 4) == _full_window_match(db_conn, match_b, 4)
    finally:
        _cleanup_match(db_conn, match_a)
        _cleanup_match(db_conn, match_b)


def _full_window_match(db_conn, match_id: UUID, radius: int) -> dict:
    resp = svc.get_map_window(
        db_conn, match_id, q_min=-radius, q_max=radius, r_min=-radius, r_max=radius
    )
    return {(int(h["hex"]["q"]), int(h["hex"]["r"])): h for h in resp["hexes"]}
