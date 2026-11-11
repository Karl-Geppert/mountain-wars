"""Database persistence tests (M2/3.1-3.5). Requires configured test database."""

from __future__ import annotations

import os
import threading
from uuid import UUID

import pytest

from mountain_wars.db.migrate import apply_migrations
from mountain_wars.db.persistence import (
    WindowQuery,
    bulk_load_world_definition,
    get_owned_hex_count,
    initialize_match_state,
    load_match_resume_state,
    query_window_hexes,
    record_turn_delta,
    reset_entrenchment_tenure,
    set_designated_capital,
    transfer_hex_ownership,
    upsert_entrenchment_tenure,
)
from mountain_wars.world.coords import AxialCoord, all_coords, in_bounds, total_hexes
from mountain_wars.world.model import HexTile, Terrain, WorldDefinition


def _make_world(radius: int, player_count: int = 2, seed: int = 1) -> WorldDefinition:
    # deterministic simple synthetic world: mostly land, capitals placed validly
    hexes = {c: HexTile(coord=c, terrain=Terrain.LAND) for c in all_coords(radius)}
    world = WorldDefinition(
        radius=radius,
        seed=seed,
        water_ratio=0.0,
        player_count=player_count,
        hexes=hexes,
    )
    # place capitals far apart on axis when possible
    cap_positions = [
        AxialCoord(-radius // 2, 0),
        AxialCoord(radius // 2, 0),
        AxialCoord(0, -radius // 2),
        AxialCoord(0, radius // 2),
    ]
    for slot in range(1, player_count + 1):
        c = cap_positions[slot - 1]
        if not in_bounds(c, radius):
            c = AxialCoord(0, 0)
        world.hexes[c] = HexTile(coord=c, terrain=Terrain.CITY, capital_slot=slot)
    return world


def _cleanup_match(conn, match_id: UUID) -> None:
    for table in [
        "intents",
        "turn_deltas",
        "troops",
        "entrenchment_tenure",
        "designated_capitals",
        "owned_hex_counters",
        "hex_state",
        "match_hex_terrain",
        "worlds",
        "matches",
    ]:
        conn.execute(f"DELETE FROM {table} WHERE match_id = %s", (match_id,))


@pytest.mark.db
def test_migrations_run_cleanly_twice(db_conn, fresh_match_id: UUID) -> None:
    apply_migrations(db_conn)
    apply_migrations(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = %s",
            ("001_initial.sql",),
        )
        row = cur.fetchone()
        assert row is not None and row[0] == 1
    # basic write/read smoke in migrated schema
    world = _make_world(radius=2, player_count=2)
    _cleanup_match(db_conn, fresh_match_id)
    bulk_load_world_definition(db_conn, fresh_match_id, world)
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM match_hex_terrain WHERE match_id = %s",
            (fresh_match_id,),
        )
        row = cur.fetchone()
        assert row is not None and row[0] == total_hexes(2)
    _cleanup_match(db_conn, fresh_match_id)


@pytest.mark.db
def test_initialize_state_full_and_partial_roster(db_conn, fresh_match_id: UUID) -> None:
    apply_migrations(db_conn)
    world = _make_world(radius=4, player_count=4, seed=10)
    _cleanup_match(db_conn, fresh_match_id)
    bulk_load_world_definition(db_conn, fresh_match_id, world)

    # partial roster: slots 1 and 3 joined out of 4
    initialize_match_state(
        db_conn,
        match_id=fresh_match_id,
        world=world,
        joined_slots=[3, 1],
        starting_troops_per_player=3,
        turn_number=1,
    )

    caps = world.capital_coords_by_slot()
    with db_conn.cursor() as cur:
        # designated capitals only for joined slots
        cur.execute(
            "SELECT slot, q, r FROM designated_capitals WHERE match_id = %s ORDER BY slot",
            (fresh_match_id,),
        )
        rows = cur.fetchall()
        assert [(r[0], r[1], r[2]) for r in rows] == [
            (1, caps[1].q, caps[1].r),
            (3, caps[3].q, caps[3].r),
        ]

        # troops placed for joined players at their capitals
        cur.execute(
            """
            SELECT slot, q, r, COUNT(*)
            FROM troops
            WHERE match_id = %s
            GROUP BY slot, q, r
            ORDER BY slot
            """,
            (fresh_match_id,),
        )
        troop_rows = cur.fetchall()
        assert troop_rows == [
            (1, caps[1].q, caps[1].r, 3),
            (3, caps[3].q, caps[3].r, 3),
        ]

        # owned counters: 1 for joined capitals, 0 others
        cur.execute(
            "SELECT slot, owned_hexes FROM owned_hex_counters WHERE match_id = %s ORDER BY slot",
            (fresh_match_id,),
        )
        assert cur.fetchall() == [(1, 1), (2, 0), (3, 1), (4, 0)]

        # hex ownership only for joined capitals
        cur.execute(
            """
            SELECT q, r, owner_slot, troop_count
            FROM hex_state
            WHERE match_id = %s AND owner_slot IS NOT NULL
            ORDER BY owner_slot
            """,
            (fresh_match_id,),
        )
        owned = cur.fetchall()
        assert len(owned) == 2
        assert (caps[1].q, caps[1].r, 1, 3) in owned
        assert (caps[3].q, caps[3].r, 3, 3) in owned

        # unfilled-slot capitals reverted: no designated capital rows for 2,4 and not owned
        cur.execute(
            "SELECT owner_slot FROM hex_state WHERE match_id = %s AND q = %s AND r = %s",
            (fresh_match_id, caps[2].q, caps[2].r),
        )
        row = cur.fetchone()
        assert row is not None and row[0] is None
        cur.execute(
            "SELECT owner_slot FROM hex_state WHERE match_id = %s AND q = %s AND r = %s",
            (fresh_match_id, caps[4].q, caps[4].r),
        )
        row = cur.fetchone()
        assert row is not None and row[0] is None

        # tenure initialized at turn 1 for joined capital control
        cur.execute(
            """
            SELECT q, r, controlling_slot, control_start_turn
            FROM entrenchment_tenure
            WHERE match_id = %s
            ORDER BY controlling_slot
            """,
            (fresh_match_id,),
        )
        ten = cur.fetchall()
        assert ten == [
            (caps[1].q, caps[1].r, 1, 1),
            (caps[3].q, caps[3].r, 3, 1),
        ]

    _cleanup_match(db_conn, fresh_match_id)


@pytest.mark.db
def test_windowed_query_returns_only_in_bounds_and_clips(db_conn, fresh_match_id: UUID) -> None:
    apply_migrations(db_conn)
    # 1M-hex target when requested; otherwise smaller synthetic for speed
    run_1m = os.environ.get("MW_TEST_1M") == "1"
    radius = 577 if run_1m else 120
    world = _make_world(radius=radius, player_count=2, seed=5)
    _cleanup_match(db_conn, fresh_match_id)
    bulk_load_world_definition(db_conn, fresh_match_id, world)

    # window extends beyond bounds: request large bbox around edge
    window = WindowQuery(
        match_id=fresh_match_id,
        q_min=radius - 2,
        q_max=radius + 10,  # beyond bounds
        r_min=-5,
        r_max=5,
    )
    rows = query_window_hexes(db_conn, window)
    assert rows, "expected some in-bounds rows"
    # all returned are in-bounds
    for row in rows:
        assert in_bounds(AxialCoord(int(row["q"]), int(row["r"])), radius)
    # none outside bounds possible; and should not return the whole map
    assert len(rows) < total_hexes(radius)
    # specifically includes edge in-bounds and excludes out-of-bounds (radius+1,0)
    coords = {(int(r["q"]), int(r["r"])) for r in rows}
    assert (radius, 0) in coords
    assert (radius + 1, 0) not in coords

    _cleanup_match(db_conn, fresh_match_id)


@pytest.mark.db
def test_owned_hex_counters_consistent_under_concurrent_updates(
    test_database_url: str, fresh_match_id: UUID
) -> None:
    import psycopg

    with psycopg.connect(test_database_url, autocommit=True) as setup_conn:
        apply_migrations(setup_conn)
        world = _make_world(radius=6, player_count=2, seed=7)
        _cleanup_match(setup_conn, fresh_match_id)
        bulk_load_world_definition(setup_conn, fresh_match_id, world)
        initialize_match_state(
            setup_conn,
            match_id=fresh_match_id,
            world=world,
            joined_slots=[1, 2],
            starting_troops_per_player=3,
        )
        # create extra neutral hexes to transfer ownership on distinct coords
        coords = [
            c
            for c in list(all_coords(6))
            if c not in {AxialCoord(-3, 0), AxialCoord(3, 0)}
        ]
        targets = coords[:40]

    errors: list[Exception] = []

    def worker(idx: int, coord: AxialCoord) -> None:
        try:
            with psycopg.connect(test_database_url, autocommit=True) as conn:
                # assign neutral -> slot 1, then slot 1 -> slot 2
                transfer_hex_ownership(
                    conn,
                    match_id=fresh_match_id,
                    q=coord.q,
                    r=coord.r,
                    from_slot=None,
                    to_slot=1,
                    turn_number=2,
                )
                transfer_hex_ownership(
                    conn,
                    match_id=fresh_match_id,
                    q=coord.q,
                    r=coord.r,
                    from_slot=1,
                    to_slot=2,
                    turn_number=2,
                )
        except Exception as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(targets)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"concurrent updates failed: {errors!r}"

    with psycopg.connect(test_database_url, autocommit=True) as conn:
        # slot 1: capital still owned (1), slot 2: capital (1) + 40 transferred = 41
        assert get_owned_hex_count(conn, fresh_match_id, 1) == 1
        assert get_owned_hex_count(conn, fresh_match_id, 2) == 41
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM hex_state WHERE match_id = %s AND owner_slot = 2",
                (fresh_match_id,),
            )
            row = cur.fetchone()
            assert row is not None and row[0] == 41
        _cleanup_match(conn, fresh_match_id)


@pytest.mark.db
def test_turn_delta_and_resume_after_restart(
    test_database_url: str, fresh_match_id: UUID
) -> None:
    import psycopg

    world = _make_world(radius=4, player_count=2, seed=11)
    caps = world.capital_coords_by_slot()
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        apply_migrations(conn)
        _cleanup_match(conn, fresh_match_id)
        bulk_load_world_definition(conn, fresh_match_id, world)
        initialize_match_state(
            conn,
            match_id=fresh_match_id,
            world=world,
            joined_slots=[1, 2],
            starting_troops_per_player=3,
            turn_number=1,
        )
        # simulate end-of-turn updates
        transfer_hex_ownership(
            conn,
            match_id=fresh_match_id,
            q=0,
            r=0,
            from_slot=None,
            to_slot=1,
            turn_number=2,
        )
        with conn.transaction():
            reset_entrenchment_tenure(conn, match_id=fresh_match_id, q=caps[2].q, r=caps[2].r)
            upsert_entrenchment_tenure(
                conn,
                match_id=fresh_match_id,
                q=0,
                r=0,
                controlling_slot=1,
                control_start_turn=2,
            )
            set_designated_capital(
                conn, match_id=fresh_match_id, slot=1, q=caps[1].q, r=caps[1].r, turn_number=2
            )
            set_designated_capital(
                conn, match_id=fresh_match_id, slot=2, q=caps[2].q, r=caps[2].r, turn_number=2
            )
            record_turn_delta(
                conn,
                match_id=fresh_match_id,
                turn_number=2,
                delta={"turn": 2, "changes": [{"q": 0, "r": 0, "owner_slot": 1}]},
            )

    # simulated restart: new connection reads persisted state
    with psycopg.connect(test_database_url, autocommit=True) as conn2:
        state = load_match_resume_state(conn2, fresh_match_id)
        assert state["match"] is not None
        assert int(state["match"]["turn_number"]) == 2
        # troops (including ids) retained
        troop_ids = {t["troop_id"] for t in state["troops"]}
        assert {"t_s1_1", "t_s1_2", "t_s1_3", "t_s2_1", "t_s2_2", "t_s2_3"}.issubset(troop_ids)
        # designated capitals retained
        dc = {(d["slot"], d["q"], d["r"]) for d in state["designated_capitals"]}
        assert (1, caps[1].q, caps[1].r) in dc and (2, caps[2].q, caps[2].r) in dc
        # tenure retained/updated
        ten = {
            (t["q"], t["r"], t["controlling_slot"], t["control_start_turn"])
            for t in state["entrenchment_tenure"]
        }
        assert (0, 0, 1, 2) in ten
        # ownership/counters retained
        counters = {c["slot"]: c["owned_hexes"] for c in state["owned_hex_counters"]}
        assert counters[1] == 2  # capital + (0,0)
        assert counters[2] == 1
        _cleanup_match(conn2, fresh_match_id)
