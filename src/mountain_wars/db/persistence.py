"""Persistence operations for worlds, matches, state, and queries (M2)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from mountain_wars.world.coords import AxialCoord, in_bounds
from mountain_wars.world.model import WorldDefinition


@dataclass(frozen=True, slots=True)
class WindowQuery:
    match_id: UUID
    q_min: int
    q_max: int
    r_min: int
    r_max: int


def bulk_load_world_definition(
    conn: psycopg.Connection, match_id: UUID, world: WorldDefinition
) -> None:
    """Bulk-load static world terrain and create world/match-hex rows."""

    with conn.transaction():
        conn.execute(
            """
            INSERT INTO worlds (match_id, seed, radius, water_ratio, player_count, definition)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (match_id) DO UPDATE SET
              seed = EXCLUDED.seed,
              radius = EXCLUDED.radius,
              water_ratio = EXCLUDED.water_ratio,
              player_count = EXCLUDED.player_count,
              definition = EXCLUDED.definition
            """,
            (
                match_id,
                world.seed,
                world.radius,
                world.water_ratio,
                world.player_count,
                json.dumps(world.to_dict()),
            ),
        )
        # bulk load terrain hexes (COPY for scale; 1M+ hexes)
        with conn.cursor() as cur:
            with cur.copy(
                """
                COPY match_hex_terrain (match_id, q, r, terrain, is_ford, base_capital_slot)
                FROM STDIN
                """
            ) as copy:
                for tile in world.hexes.values():
                    copy.write_row(
                        (
                            match_id,
                            tile.coord.q,
                            tile.coord.r,
                            tile.terrain.value,
                            bool(tile.is_ford),
                            tile.capital_slot,
                        )
                    )


def initialize_match_state(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    world: WorldDefinition,
    joined_slots: Sequence[int],
    starting_troops_per_player: int,
    state: str = "ACTIVE",
    turn_number: int = 1,
) -> None:
    """Initialize match dynamic state per M2: capitals, troops, counters, tenure, hex state."""

    joined = sorted(set(joined_slots))
    if len(joined) < 2:
        raise ValueError("at least 2 joined players required")
    if not all(1 <= s <= world.player_count for s in joined):
        raise ValueError("joined slots out of range")
    if starting_troops_per_player < 3:
        raise ValueError("starting_troops_per_player must be >= 3")

    capitals_by_slot = world.capital_coords_by_slot()
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO matches (
                match_id, state, mode, player_count, turn_length_seconds,
                starting_troops_per_player, turn_number
            ) VALUES (%s, %s, 'domination', %s, 30, %s, %s)
            ON CONFLICT (match_id) DO UPDATE SET
                state = EXCLUDED.state,
                player_count = EXCLUDED.player_count,
                starting_troops_per_player = EXCLUDED.starting_troops_per_player,
                turn_number = EXCLUDED.turn_number
            """,
            (match_id, state, world.player_count, starting_troops_per_player, turn_number),
        )

        # reset dynamic tables for idempotent init in tests/dev flows
        conn.execute("DELETE FROM intents WHERE match_id = %s", (match_id,))
        conn.execute("DELETE FROM turn_deltas WHERE match_id = %s", (match_id,))
        conn.execute("DELETE FROM troops WHERE match_id = %s", (match_id,))
        conn.execute("DELETE FROM entrenchment_tenure WHERE match_id = %s", (match_id,))
        conn.execute("DELETE FROM designated_capitals WHERE match_id = %s", (match_id,))
        conn.execute("DELETE FROM owned_hex_counters WHERE match_id = %s", (match_id,))
        conn.execute("DELETE FROM hex_state WHERE match_id = %s", (match_id,))

        # counters for all slots (0) and designate capitals for joined; revert unfilled
        for slot in range(1, world.player_count + 1):
            conn.execute(
                "INSERT INTO owned_hex_counters (match_id, slot, owned_hexes) VALUES (%s, %s, 0)",
                (match_id, slot),
            )

        # hex_state defaults: all in-bounds terrain hexes unowned unless capital of joined slot
        # initialize from terrain table
        conn.execute(
            """
            INSERT INTO hex_state (match_id, q, r, owner_slot, troop_count, updated_turn)
            SELECT match_id, q, r, NULL, 0, %s
            FROM match_hex_terrain
            WHERE match_id = %s
            """,
            (turn_number, match_id),
        )

        troop_rows: list[tuple[Any, ...]] = []
        for slot in joined:
            cap = capitals_by_slot.get(slot)
            if cap is None:
                raise ValueError(f"missing capital for slot {slot}")
            # designated capital persisted for joined player
            conn.execute(
                """
                INSERT INTO designated_capitals (match_id, slot, q, r, updated_turn)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (match_id, slot, cap.q, cap.r, turn_number),
            )
            # own only capital hex at start
            conn.execute(
                """
                UPDATE hex_state
                SET owner_slot = %s, troop_count = %s, updated_turn = %s
                WHERE match_id = %s AND q = %s AND r = %s
                """,
                (slot, starting_troops_per_player, turn_number, match_id, cap.q, cap.r),
            )
            conn.execute(
                "UPDATE owned_hex_counters SET owned_hexes = 1 WHERE match_id = %s AND slot = %s",
                (match_id, slot),
            )
            # entrenchment tenure starts at initial placement (turn 1 control)
            conn.execute(
                """
                INSERT INTO entrenchment_tenure (
                    match_id, q, r, controlling_slot, control_start_turn
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (match_id, cap.q, cap.r, slot, turn_number),
            )
            for i in range(1, starting_troops_per_player + 1):
                troop_id = f"t_s{slot}_{i}"
                troop_rows.append((match_id, troop_id, slot, cap.q, cap.r, True, turn_number))

        if troop_rows:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    troop_rows,
                )

        # unfilled-slot capitals revert: non-capital, unowned, no troops, terrain retained.
        # (base_capital_slot remains in terrain for reference but no dynamic capital status.)


def query_window_hexes(conn: psycopg.Connection, window: WindowQuery) -> list[dict[str, Any]]:
    """Return in-bounds hexes in requested bbox window for the match, using indexed lookup."""

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT radius FROM worlds WHERE match_id = %s", (window.match_id,))
        row = cur.fetchone()
        if row is None:
            return []
        radius = int(row["radius"])
        cur.execute(
            """
            SELECT
              t.q, t.r, t.terrain, t.is_ford, t.base_capital_slot,
              h.owner_slot, h.troop_count,
              dc.slot AS capital_player_slot
            FROM match_hex_terrain t
            LEFT JOIN hex_state h
              ON h.match_id = t.match_id AND h.q = t.q AND h.r = t.r
            LEFT JOIN designated_capitals dc
              ON dc.match_id = t.match_id AND dc.q = t.q AND dc.r = t.r
            WHERE t.match_id = %s
              AND t.q BETWEEN %s AND %s
              AND t.r BETWEEN %s AND %s
            ORDER BY t.q, t.r
            """,
            (window.match_id, window.q_min, window.q_max, window.r_min, window.r_max),
        )
        rows = cur.fetchall()
    # clip to in-bounds only (window may extend beyond bounds)
    result: list[dict[str, Any]] = []
    for item in rows:
        if in_bounds(AxialCoord(int(item["q"]), int(item["r"])), radius):
            result.append(dict(item))
    return result


def get_owned_hex_count(conn: psycopg.Connection, match_id: UUID, slot: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT owned_hexes FROM owned_hex_counters WHERE match_id = %s AND slot = %s",
            (match_id, slot),
        )
        row = cur.fetchone()
        return int(row[0]) if row else 0


def transfer_hex_ownership(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    q: int,
    r: int,
    from_slot: int | None,
    to_slot: int | None,
    turn_number: int,
) -> None:
    """Apply a single ownership change transactionally (updates hex_state and counters)."""

    with conn.transaction():
        cur = conn.execute(
            "SELECT owner_slot FROM hex_state WHERE match_id = %s AND q = %s AND r = %s FOR UPDATE",
            (match_id, q, r),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError("hex_state row not found")
        current = row[0]
        if current != from_slot:
            # allow idempotent/no-op when already in expected state in some flows, but be strict-ish
            from_slot = current
        if from_slot == to_slot:
            return
        conn.execute(
            """
            UPDATE hex_state
            SET owner_slot = %s, updated_turn = %s
            WHERE match_id = %s AND q = %s AND r = %s
            """,
            (to_slot, turn_number, match_id, q, r),
        )
        if from_slot is not None:
            conn.execute(
                """
                UPDATE owned_hex_counters
                SET owned_hexes = GREATEST(owned_hexes - 1, 0)
                WHERE match_id = %s AND slot = %s
                """,
                (match_id, from_slot),
            )
        if to_slot is not None:
            conn.execute(
                """
                UPDATE owned_hex_counters
                SET owned_hexes = owned_hexes + 1
                WHERE match_id = %s AND slot = %s
                """,
                (match_id, to_slot),
            )


def record_turn_delta(
    conn: psycopg.Connection, *, match_id: UUID, turn_number: int, delta: dict[str, Any]
) -> None:
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO turn_deltas (match_id, turn_number, delta)
            VALUES (%s, %s, %s::jsonb)
            ON CONFLICT (match_id, turn_number) DO UPDATE SET delta = EXCLUDED.delta
            """,
            (match_id, turn_number, json.dumps(delta)),
        )
        conn.execute(
            "UPDATE matches SET turn_number = %s WHERE match_id = %s",
            (turn_number, match_id),
        )


def upsert_entrenchment_tenure(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    q: int,
    r: int,
    controlling_slot: int,
    control_start_turn: int,
) -> None:
    conn.execute(
        """
        INSERT INTO entrenchment_tenure (match_id, q, r, controlling_slot, control_start_turn)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (match_id, q, r, controlling_slot)
        DO UPDATE SET control_start_turn = EXCLUDED.control_start_turn
        """,
        (match_id, q, r, controlling_slot, control_start_turn),
    )


def reset_entrenchment_tenure(
    conn: psycopg.Connection, *, match_id: UUID, q: int, r: int, controlling_slot: int | None = None
) -> None:
    if controlling_slot is None:
        conn.execute(
            "DELETE FROM entrenchment_tenure WHERE match_id = %s AND q = %s AND r = %s",
            (match_id, q, r),
        )
    else:
        conn.execute(
            """
            DELETE FROM entrenchment_tenure
            WHERE match_id = %s AND q = %s AND r = %s AND controlling_slot = %s
            """,
            (match_id, q, r, controlling_slot),
        )


def set_designated_capital(
    conn: psycopg.Connection, *, match_id: UUID, slot: int, q: int, r: int, turn_number: int
) -> None:
    conn.execute(
        """
        INSERT INTO designated_capitals (match_id, slot, q, r, updated_turn)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (match_id, slot)
        DO UPDATE SET q = EXCLUDED.q, r = EXCLUDED.r, updated_turn = EXCLUDED.updated_turn
        """,
        (match_id, slot, q, r, turn_number),
    )


def load_match_resume_state(conn: psycopg.Connection, match_id: UUID) -> dict[str, Any]:
    """Load persisted state needed to resume a match."""

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM matches WHERE match_id = %s", (match_id,))
        match = cur.fetchone()
        cur.execute(
            """
            SELECT slot, q, r, updated_turn
            FROM designated_capitals
            WHERE match_id = %s
            ORDER BY slot
            """,
            (match_id,),
        )
        capitals = cur.fetchall()
        cur.execute(
            """
            SELECT match_id, troop_id, slot, q, r, alive, spawned_turn
            FROM troops
            WHERE match_id = %s
            ORDER BY troop_id
            """,
            (match_id,),
        )
        troops = cur.fetchall()
        cur.execute(
            """
            SELECT q, r, controlling_slot, control_start_turn
            FROM entrenchment_tenure WHERE match_id = %s
            ORDER BY q, r, controlling_slot
            """,
            (match_id,),
        )
        tenures = cur.fetchall()
        cur.execute(
            "SELECT slot, owned_hexes FROM owned_hex_counters WHERE match_id = %s ORDER BY slot",
            (match_id,),
        )
        counters = cur.fetchall()
        cur.execute(
            "SELECT q, r, owner_slot, troop_count FROM hex_state WHERE match_id = %s ORDER BY q, r",
            (match_id,),
        )
        hexes = cur.fetchall()
    return {
        "match": dict(match) if match else None,
        "designated_capitals": [dict(r) for r in capitals],
        "troops": [dict(r) for r in troops],
        "entrenchment_tenure": [dict(r) for r in tenures],
        "owned_hex_counters": [dict(r) for r in counters],
        "hex_state": [dict(r) for r in hexes],
    }
