"""Turn and action services (M4)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from mountain_wars.services.matches import ServiceError
from mountain_wars.world.coords import AxialCoord, hex_distance, in_bounds


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class TroopInfo:
    troop_id: str
    slot: int
    q: int
    r: int
    alive: bool


def _load_match_turn_context(conn: psycopg.Connection, match_id: UUID) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT match_id, state, turn_number, turn_length_seconds, started_at,
                   window_ends_at, current_turn_seed, last_turn_seed
            FROM matches WHERE match_id = %s
            """,
            (match_id,),
        )
        m = cur.fetchone()
    if not m:
        raise ServiceError(404, "not_found", "Match not found")
    return dict(m)


def _load_world_radius(conn: psycopg.Connection, match_id: UUID) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT radius FROM worlds WHERE match_id = %s", (match_id,))
        row = cur.fetchone()
    if not row:
        raise ServiceError(404, "not_found", "World not found for match")
    return int(row[0])


def _load_troops(conn: psycopg.Connection, match_id: UUID) -> dict[str, TroopInfo]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT troop_id, slot, q, r, alive FROM troops WHERE match_id = %s",
            (match_id,),
        )
        rows = cur.fetchall()
    return {
        r["troop_id"]: TroopInfo(
            troop_id=r["troop_id"],
            slot=int(r["slot"]),
            q=int(r["q"]),
            r=int(r["r"]),
            alive=bool(r["alive"]),
        )
        for r in rows
    }


def _hex_occupants_by_slot(
    troops: dict[str, TroopInfo],
) -> dict[tuple[int, int], dict[int, int]]:
    occ: dict[tuple[int, int], dict[int, int]] = {}
    for t in troops.values():
        if not t.alive:
            continue
        key = (t.q, t.r)
        slot_map = occ.setdefault(key, {})
        slot_map[t.slot] = slot_map.get(t.slot, 0) + 1
    return occ


def _terrain_map(
    conn: psycopg.Connection, match_id: UUID, coords: set[tuple[int, int]]
) -> dict[tuple[int, int], dict[str, Any]]:
    if not coords:
        return {}
    qs = [c[0] for c in coords]
    rs = [c[1] for c in coords]
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            WITH wanted AS (
              SELECT unnest(%s::int[]) AS q, unnest(%s::int[]) AS r
            )
            SELECT t.q, t.r, t.terrain, t.is_ford
            FROM wanted w
            JOIN match_hex_terrain t ON t.match_id=%s AND t.q=w.q AND t.r=w.r
            """,
            (qs, rs, match_id),
        )
        rows = cur.fetchall()
    return {(int(r["q"]), int(r["r"])): dict(r) for r in rows}


def _is_passable_terrain(terrain: str | None, is_ford: bool) -> bool:
    if terrain in ("land", "city"):
        return True
    if terrain == "water" and is_ford:
        return True
    return False


def submit_actions(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    slot: int,
    actions: list[dict[str, Any]],
    declare_pass: bool = False,
) -> dict[str, Any]:
    # resolve deadline if due before accepting actions for the (possibly old) turn
    resolve_turn_if_ready(conn, match_id)
    with conn.transaction():
        match = _load_match_turn_context(conn, match_id)
        if match["state"] != "ACTIVE":
            raise ServiceError(409, "invalid_state", "Match is not ACTIVE")
        turn = int(match.get("turn_number") or 0)
        if turn < 1:
            raise ServiceError(409, "invalid_state", "Match has not started")
        # if window ended but resolve didn't advance (shouldn't happen), reject
        we = match.get("window_ends_at")
        if we is not None and _utcnow() > we:
            raise ServiceError(409, "turn_window_closed", "Turn window is closed")

        radius = _load_world_radius(conn, match_id)
        troops = _load_troops(conn, match_id)
        occ = _hex_occupants_by_slot(troops)

        # load existing actions for this player/turn
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT troop_id
                FROM turn_actions
                WHERE match_id = %s AND turn_number = %s AND slot = %s
                """,
                (match_id, turn, slot),
            )
            acted = {row[0] for row in cur.fetchall()}

        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        # cap: total actions per turn at troops controlled (per player)
        player_troop_count = sum(1 for t in troops.values() if t.alive and t.slot == slot)
        remaining_capacity = max(player_troop_count - len(acted), 0)

        for action in actions:
            troop_id = action.get("troop_id")
            action_type = action.get("type")
            if not troop_id or not action_type:
                rejected.append(
                    {
                        "troop_id": troop_id,
                        "type": action_type,
                        "code": "invalid_action",
                        "message": "Missing troop_id or type",
                    }
                )
                continue
            if troop_id in acted:
                rejected.append(
                    {
                        "troop_id": troop_id,
                        "type": action_type,
                        "code": "troop_already_acted",
                        "message": "Troop already acted this turn",
                    }
                )
                continue
            troop = troops.get(troop_id)
            if troop is None or not troop.alive or troop.slot != slot:
                rejected.append(
                    {
                        "troop_id": troop_id,
                        "type": action_type,
                        "code": "invalid_action",
                        "message": "Troop not found or not owned",
                    }
                )
                continue
            if len(accepted) >= remaining_capacity:
                rejected.append(
                    {
                        "troop_id": troop_id,
                        "type": action_type,
                        "code": "invalid_action",
                        "message": "Per-turn action cap reached",
                    }
                )
                continue

            ok, msg = _validate_action(
                conn,
                match_id=match_id,
                radius=radius,
                action=action,
                troop=troop,
                occ=occ,
            )
            if not ok:
                rejected.append(
                    {
                        "troop_id": troop_id,
                        "type": action_type,
                        "code": "invalid_action",
                        "message": msg or "Invalid action",
                    }
                )
                continue

            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO turn_actions (
                        match_id, turn_number, slot, troop_id, action_type, payload
                    )
                    VALUES (%s,%s,%s,%s,%s,%s::jsonb)
                    """,
                    (match_id, turn, slot, troop_id, action_type, json.dumps(action)),
                )
                # also record in intents table for resolution pipeline compatibility
                cur.execute(
                    """
                    INSERT INTO intents (
                        match_id, turn_number, troop_id, slot, action_type, payload, status
                    )
                    VALUES (%s,%s,%s,%s,%s,%s::jsonb,'accepted')
                    ON CONFLICT (match_id, turn_number, troop_id)
                    DO UPDATE SET
                        action_type=EXCLUDED.action_type,
                        payload=EXCLUDED.payload,
                        status='accepted'
                    """,
                    (match_id, turn, troop_id, slot, action_type, json.dumps(action)),
                )
            acted.add(troop_id)
            accepted.append({"troop_id": troop_id, "type": action_type})

        # pass flag recorded minimally in matches.actions_submitted JSON (non-authoritative)
        if declare_pass:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT actions_submitted FROM matches WHERE match_id=%s", (match_id,))
                row = cur.fetchone()
                data = row["actions_submitted"] if row and row.get("actions_submitted") else {}
                if not isinstance(data, dict):
                    data = {}
                data[str(slot)] = {"passed": True, "turn": turn}
                cur.execute(
                    "UPDATE matches SET actions_submitted=%s::jsonb WHERE match_id=%s",
                    (json.dumps(data), match_id),
                )

    # early resolve if all players are done
    resolve_turn_if_ready(conn, match_id)
    return {"turn": turn, "accepted": accepted, "rejected": rejected, "passed": bool(declare_pass)}


def _validate_action(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    radius: int,
    action: dict[str, Any],
    troop: TroopInfo,
    occ: dict[tuple[int, int], dict[int, int]],
) -> tuple[bool, str | None]:
    action_type = action.get("type")
    origin = AxialCoord(troop.q, troop.r)
    if action_type == "look":
        return True, None
    if action_type == "defend":
        return True, None
    if action_type in ("move", "retreat"):
        to = action.get("to") or {}
        if "q" not in to or "r" not in to:
            return False, "Missing destination"
        dest = AxialCoord(int(to["q"]), int(to["r"]))
        if not in_bounds(dest, radius):
            return False, "Destination out of bounds"
        if hex_distance(origin, dest) != 1:
            return False, "Destination must be adjacent"
        tmap = _terrain_map(conn, match_id, {(dest.q, dest.r)})
        info = tmap.get((dest.q, dest.r))
        if not info or not _is_passable_terrain(info.get("terrain"), bool(info.get("is_ford"))):
            return False, "Destination not passable"
        dest_slots = occ.get((dest.q, dest.r), {})
        friendly_count = dest_slots.get(troop.slot, 0)
        enemy_count = sum(c for s, c in dest_slots.items() if s != troop.slot)
        if action_type == "move":
            # move allowed to empty, enemy (attack), or friendly (merge)
            return True, None
        if action_type == "retreat":
            # retreat valid only into adjacent hex occupied by friendly troops
            if friendly_count <= 0:
                return False, "Retreat destination must be occupied by friendly troops"
            # reject if enemy present
            if enemy_count > 0:
                return False, "Retreat destination must not be enemy-occupied"
            return True, None
    return False, "Unsupported action type"


def _joined_slots(conn: psycopg.Connection, match_id: UUID) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT slot FROM match_players WHERE match_id = %s ORDER BY slot",
            (match_id,),
        )
        return [int(r[0]) for r in cur.fetchall()]


def _alive_troop_ids_by_slot(
    conn: psycopg.Connection, match_id: UUID
) -> dict[int, set[str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT slot, troop_id FROM troops WHERE match_id = %s AND alive = TRUE",
            (match_id,),
        )
        rows = cur.fetchall()
    out: dict[int, set[str]] = {}
    for slot, troop_id in rows:
        out.setdefault(int(slot), set()).add(str(troop_id))
    return out


def _player_done(
    conn: psycopg.Connection, match_id: UUID, turn: int, slot: int, alive_ids: set[str]
) -> bool:
    # explicit pass for this turn counts as done
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT actions_submitted FROM matches WHERE match_id = %s",
            (match_id,),
        )
        row = cur.fetchone()
    data = (row.get("actions_submitted") if row else None) or {}
    if not isinstance(data, dict):
        data = {}
    entry = data.get(str(slot)) or {}
    if isinstance(entry, dict) and entry.get("passed") and int(entry.get("turn", -1)) == turn:
        return True
    if not alive_ids:
        return True
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT troop_id FROM turn_actions
            WHERE match_id = %s AND turn_number = %s AND slot = %s
            """,
            (match_id, turn, slot),
        )
        acted = {r[0] for r in cur.fetchall()}
    return alive_ids.issubset(acted)


def _all_players_done(conn: psycopg.Connection, match_id: UUID, turn: int) -> bool:
    slots = _joined_slots(conn, match_id)
    if not slots:
        return False
    by_slot = _alive_troop_ids_by_slot(conn, match_id)
    for slot in slots:
        if not _player_done(conn, match_id, turn, slot, by_slot.get(slot, set())):
            return False
    return True


def _materialize_default_intents(conn: psycopg.Connection, match_id: UUID, turn: int) -> None:
    """Ensure every alive troop has an intent for the turn (default defend/hold)."""
    by_slot = _alive_troop_ids_by_slot(conn, match_id)
    for slot, troop_ids in by_slot.items():
        for troop_id in troop_ids:
            payload = {"type": "defend", "troop_id": troop_id, "defaulted": True}
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO intents (
                        match_id, turn_number, troop_id, slot, action_type, payload, status
                    )
                    VALUES (%s,%s,%s,%s,'defend',%s::jsonb,'defaulted')
                    ON CONFLICT (match_id, turn_number, troop_id) DO NOTHING
                    """,
                    (match_id, turn, troop_id, slot, json.dumps(payload)),
                )


def _next_turn_seed(current: int | None, initial: int | None, turn: int) -> int:
    base = current if current is not None else (initial if initial is not None else 0)
    # deterministic simple evolution; disclosed after turn resolution
    return ((int(base) * 6364136223846793005) + 1442695040888963407 + turn) & 0x7FFFFFFFFFFFFFFF


def resolve_turn_if_ready(
    conn: psycopg.Connection, match_id: UUID, *, force_deadline: bool = False
) -> bool:
    """Advance turn if deadline passed or all players done. Returns True if advanced."""
    with conn.transaction():
        match = _load_match_turn_context(conn, match_id)
        if match["state"] != "ACTIVE":
            return False
        turn = int(match.get("turn_number") or 0)
        if turn < 1:
            return False
        now = _utcnow()
        deadline = match.get("window_ends_at")
        due = force_deadline or (deadline is not None and now >= deadline)
        if not due and not _all_players_done(conn, match_id, turn):
            return False

        _materialize_default_intents(conn, match_id, turn)
        # Mark intents resolved (effect application beyond defaults TBD in full resolver)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE intents
                SET status = CASE WHEN status = 'accepted' THEN 'resolved' ELSE status END
                WHERE match_id = %s AND turn_number = %s
                """,
                (match_id, turn),
            )
            cur.execute(
                """
                INSERT INTO turn_deltas (match_id, turn_number, delta)
                VALUES (%s, %s, %s::jsonb)
                ON CONFLICT DO NOTHING
                """,
                (
                    match_id,
                    turn,
                    json.dumps({"turn": turn, "resolved": True, "effects": "minimal"}),
                ),
            )

        # rotate seeds/windows for next turn (M4 lifecycle; income/win/combat effects pending)
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT initial_seed, current_turn_seed, turn_length_seconds
                FROM matches WHERE match_id = %s
                """,
                (match_id,),
            )
            row = cur.fetchone() or {}
        initial = row.get("initial_seed")
        current_seed = row.get("current_turn_seed")
        tlen = int(row.get("turn_length_seconds") or 30)
        next_turn = turn + 1
        next_seed = _next_turn_seed(current_seed, initial, next_turn)
        new_start = _utcnow()
        new_end = new_start + timedelta(seconds=tlen)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE matches
                SET last_turn_seed = %s,
                    current_turn_seed = %s,
                    turn_number = %s,
                    window_started_at = %s,
                    window_ends_at = %s,
                    actions_submitted = '{}'::jsonb,
                    updated_at = %s
                WHERE match_id = %s
                """,
                (current_seed, next_seed, next_turn, new_start, new_end, new_start, match_id),
            )
        return True


def maybe_auto_resolve(conn: psycopg.Connection, match_id: UUID) -> bool:
    try:
        return resolve_turn_if_ready(conn, match_id)
    except Exception:
        return False
