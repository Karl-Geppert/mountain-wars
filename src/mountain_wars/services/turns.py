"""Turn and action services (M4)."""

from __future__ import annotations

import json
import time as _time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import structlog
from psycopg.rows import dict_row

from mountain_wars import metrics
from mountain_wars.logging import get_logger
from mountain_wars.services import combat as combat_svc
from mountain_wars.services.matches import ServiceError
from mountain_wars.world.coords import AxialCoord, hex_distance, in_bounds

logger = get_logger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class TroopInfo:
    troop_id: str
    slot: int
    q: int
    r: int
    alive: bool
    spawned_turn: int = 0


def _load_match_turn_context(conn: psycopg.Connection, match_id: UUID) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT match_id, state, turn_number, turn_length_seconds, started_at,
                   window_ends_at, current_turn_seed, last_turn_seed,
                   COALESCE(no_progress_turns,0) AS no_progress_turns,
                   COALESCE(no_progress_threshold,50) AS no_progress_threshold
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
            "SELECT troop_id, slot, q, r, alive, spawned_turn FROM troops WHERE match_id = %s",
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
            spawned_turn=int(r["spawned_turn"]),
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
            if troop.spawned_turn > turn:
                # income-spawned troops (4.6) are not actionable in the turn they spawn
                rejected.append(
                    {
                        "troop_id": troop_id,
                        "type": action_type,
                        "code": "not_actionable_yet",
                        "message": "Troop is not actionable until the turn after it spawns",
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
                    ON CONFLICT (match_id, turn_number, troop_id)
                    DO UPDATE SET
                        action_type=EXCLUDED.action_type,
                        payload=EXCLUDED.payload,
                        submitted_at=NOW()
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

            # staged combat formation (decision 37): an accepted move into an
            # enemy-occupied hex forms/extends the attack unit; moves into an empty
            # hex register an entrant (contest forms at the second slot) so the
            # resulting combat steps are addressable in-window
            if action_type == "move":
                to = action.get("to") or {}
                if isinstance(to, dict) and "q" in to and "r" in to:
                    combat_svc.form_attack_for_move(
                        conn,
                        match_id=match_id,
                        turn=turn,
                        slot=slot,
                        troop_ids=[troop_id],
                        dest=(int(to["q"]), int(to["r"])),
                        turn_seed=match.get("current_turn_seed"),
                    )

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
    if accepted:
        metrics.ACTIONS_SUBMITTED_TOTAL.labels(match_id=str(match_id)).inc(len(accepted))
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
            """
            SELECT slot FROM match_players
            WHERE match_id = %s AND COALESCE(eliminated, FALSE)=FALSE
            ORDER BY slot
            """,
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


def _all_players_explicitly_passed(conn: psycopg.Connection, match_id: UUID, turn: int) -> bool:
    slots = _joined_slots(conn, match_id)
    if not slots:
        return False
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT actions_submitted FROM matches WHERE match_id = %s", (match_id,))
        row = cur.fetchone()
    data = (row.get("actions_submitted") if row else None) or {}
    if not isinstance(data, dict):
        data = {}
    for slot in slots:
        entry = data.get(str(slot)) or {}
        if not (
            isinstance(entry, dict)
            and entry.get("passed")
            and int(entry.get("turn", -1)) == turn
        ):
            return False
    return True


def _all_players_done(conn: psycopg.Connection, match_id: UUID, turn: int) -> bool:
    slots = _joined_slots(conn, match_id)
    if not slots:
        return False
    by_slot = _alive_troop_ids_by_slot(conn, match_id)
    all_actions_or_pass = True
    for slot in slots:
        if not _player_done(conn, match_id, turn, slot, by_slot.get(slot, set())):
            all_actions_or_pass = False
            break
    if not all_actions_or_pass:
        return False
    # explicit pass by everyone ends window immediately (unassigned attacks repelled at resolve)
    if _all_players_explicitly_passed(conn, match_id, turn):
        return True
    # keep assignment window open when attacks are still awaiting assignment
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1 FROM attacks
            WHERE match_id = %s AND turn_number = %s AND status = 'awaiting_assignment'
            LIMIT 1
            """,
            (match_id, turn),
        )
        if cur.fetchone() is not None:
            return False
    # keep assignment window open when staged combat steps await required assignments
    if combat_svc.pending_steps_for_turn(conn, match_id, turn):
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


def _intent_dest(
    action_type: str, payload: dict[str, Any], troop: TroopInfo
) -> tuple[int, int] | None:
    if action_type in ("move", "retreat"):
        to = payload.get("to") or {}
        if "q" in to and "r" in to:
            return (int(to["q"]), int(to["r"]))
    return None


def _apply_noncombat_resolution(
    conn: psycopg.Connection, match_id: UUID, turn: int, *, turn_seed: int | None = None
) -> dict[str, Any]:
    """Apply simultaneous intents where no combat/contest is required (M4 subset).

    - defend/look/defaulted/hold: no position change
    - swaps and converging friendly merges/moves to empty: applied
    - retreats: applied only if destination still friendly-occupied at resolution
    - attacks/contested entries/complex conflicts: held (pending M5+)
    Ownership/counters/tenure/income/win effects are not fully applied here.
    """
    troops = _load_troops(conn, match_id)
    occ_start: dict[tuple[int, int], dict[int, list[str]]] = {}
    for tr in troops.values():
        if not tr.alive:
            continue
        occ_start.setdefault((tr.q, tr.r), {}).setdefault(tr.slot, []).append(tr.troop_id)

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT troop_id, slot, action_type, payload, status
            FROM intents
            WHERE match_id = %s AND turn_number = %s
            """,
            (match_id, turn),
        )
        intents = [dict(r) for r in cur.fetchall()]

    intent_by_troop: dict[str, dict[str, Any]] = {}
    for it in intents:
        intent_by_troop[str(it["troop_id"])] = it

    # troops committed to staged combat steps (formed at action intake) are resolved
    # by the combat pass, not by the movement pass
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT at.troop_id FROM attack_troops at
            JOIN attacks a ON a.match_id = at.match_id AND a.attack_id = at.attack_id
            WHERE a.match_id = %s AND a.turn_number = %s
            """,
            (match_id, turn),
        )
        committed_ids = {str(r[0]) for r in cur.fetchall()}

    move_intents: dict[str, dict[str, Any]] = {}
    for troop_id, it in intent_by_troop.items():
        if troop_id in committed_ids:
            continue
        t: TroopInfo | None = troops.get(troop_id)
        if t is None or not t.alive:
            continue
        at = str(it.get("action_type") or "")
        payload = it.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        dest = _intent_dest(at, payload, t)
        if dest is None:
            continue
        move_intents[troop_id] = {
            "action_type": at,
            "dest": dest,
            "slot": t.slot,
            "origin": (t.q, t.r),
        }

    swaps: set[frozenset[str]] = set()
    for tid, info in move_intents.items():
        if info["action_type"] not in ("move", "retreat"):
            continue
        origin = info["origin"]
        dest = info["dest"]
        for tid2, info2 in move_intents.items():
            if tid2 <= tid:
                continue
            if info2["origin"] == dest and info2["dest"] == origin:
                swaps.add(frozenset({tid, tid2}))

    dest_to_troops: dict[tuple[int, int], list[str]] = {}
    for tid, info in move_intents.items():
        dest_to_troops.setdefault(info["dest"], []).append(tid)

    applied: set[str] = set()
    held: set[str] = set()
    affected: set[tuple[int, int]] = set()

    for pair in swaps:
        a, b = sorted(pair)
        ia, ib = move_intents[a], move_intents[b]
        ok_a = _can_apply_move_intent(ia, occ_start, swapping=True)
        ok_b = _can_apply_move_intent(ib, occ_start, swapping=True)
        if (
            ok_a
            and ok_b
            and ia["action_type"] in ("move", "retreat")
            and ib["action_type"] in ("move", "retreat")
        ):
            applied.update(pair)
        else:
            held.update(pair)

    processed: set[str] = set()
    # process move intents grouped by destination for conflict/attack handling
    for dest in sorted(dest_to_troops.keys()):
        movers = [m for m in dest_to_troops[dest] if m in move_intents]
        if not movers:
            continue
        # skip if all already handled (e.g. swaps)
        if all(m in applied or m in held or m in processed for m in movers):
            continue
        # exclude troops already in resolved swaps
        active_movers = [m for m in movers if m not in applied and m not in held]
        if not active_movers:
            continue
        # if any involved in swap pair marked held, be conservative for that troop
        for m in list(active_movers):
            if any(frozenset({m, x}) in swaps and x in held for x in movers):
                held.add(m)
                processed.add(m)
        active_movers = [m for m in active_movers if m not in held]
        if not active_movers:
            continue

        start_slots = set(occ_start.get(dest, {}).keys())
        mover_slots = {move_intents[m]["slot"] for m in active_movers}
        # defenders present at start (not same as any mover slot's friendly merge target context)
        defender_slots_present = [s for s in start_slots if s not in mover_slots]
        has_defenders = len(defender_slots_present) > 0

        # retreats targeting this dest (retreat intents) - handle simply
        retreat_movers = [m for m in active_movers if move_intents[m]["action_type"] == "retreat"]
        move_movers = [m for m in active_movers if move_intents[m]["action_type"] == "move"]
        if retreat_movers:
            # retreat valid only to friendly-occupied (no enemies) at resolution per checks
            for m in retreat_movers:
                if not _can_apply_move_intent(move_intents[m], occ_start, swapping=False):
                    held.add(m)
                else:
                    # treat as friendly move if conditions ok and not conflicting
                    move_movers.append(m)
                processed.add(m)
            move_movers = [m for m in move_movers if m not in held and m not in applied]

        if not move_movers:
            continue

        mover_slots = {move_intents[m]["slot"] for m in move_movers}
        if has_defenders and all(
            move_intents[m]["action_type"] == "move" for m in move_movers
        ):
            # enemy-occupied dest: these movers must have formed attack units at
            # intake (committed troops are excluded above). Defensive fallback:
            # hold rather than create combat state at resolution.
            for m in move_movers:
                held.add(m)
                processed.add(m)
                affected.add(move_intents[m]["origin"])
            affected.add(dest)
            continue

        if len(mover_slots) > 1 and not has_defenders:
            # multi-slot entry into an unoccupied hex: participants joined the
            # contested-entry contest at intake. Defensive fallback: hold.
            for m in move_movers:
                held.add(m)
                processed.add(m)
                affected.add(move_intents[m]["origin"])
            affected.add(dest)
            continue

        # non-attack moves/merges: single slot moving into empty or friendly hex
        slot = next(iter(mover_slots)) if mover_slots else None
        if slot is None:
            continue
        # ensure applicable and no enemy conflict
        group_ok = True
        for m in move_movers:
            if not _can_apply_move_intent(move_intents[m], occ_start, swapping=False):
                group_ok = False
                break
            ms = move_intents[m]["slot"]
            if any(s != ms for s in start_slots) and move_intents[m]["action_type"] == "move":
                group_ok = False
                break
        if not group_ok:
            for m in move_movers:
                held.add(m)
                processed.add(m)
            continue
        for m in move_movers:
            if m not in held and m not in applied:
                applied.add(m)
                processed.add(m)

    moved = 0
    for tid in applied:
        info = move_intents[tid]
        dest = info["dest"]
        origin = info["origin"]
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                (dest[0], dest[1], match_id, tid),
            )
        moved += 1
        affected.add(origin)
        affected.add(dest)

    with conn.cursor() as cur:
        cur.execute(
            "SELECT troop_id FROM intents WHERE match_id=%s AND turn_number=%s",
            (match_id, turn),
        )
        all_ids = [r[0] for r in cur.fetchall()]
    for tid in all_ids:
        if tid in applied:
            status = "applied"
        elif tid in committed_ids:
            status = "attack_declared"
        elif tid in held or tid in move_intents:
            status = "held"
        else:
            status = "applied"
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE intents SET status=%s WHERE match_id=%s AND turn_number=%s AND troop_id=%s",
                (status, match_id, turn, tid),
            )

    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM attacks WHERE match_id=%s AND turn_number=%s",
            (match_id, turn),
        )
        row = cur.fetchone()
        attacks_created = int(row[0]) if row else 0

    return {
        "applied_moves": moved,
        "held": len(
            [t for t in all_ids if t in held or (t in move_intents and t not in applied)]
        ),
        "attacks_created": attacks_created,
        "affected_hexes": [list(h) for h in sorted(affected)],
    }


def _can_apply_move_intent(
    info: dict[str, Any],
    occ_start: dict[tuple[int, int], dict[int, list[str]]],
    *,
    swapping: bool,
) -> bool:
    at = info["action_type"]
    slot = int(info["slot"])
    dest = info["dest"]
    dest_slots = occ_start.get(dest, {})
    friendly = sum(len(ids) for s, ids in dest_slots.items() if s == slot)
    enemies = sum(len(ids) for s, ids in dest_slots.items() if s != slot)
    if at == "retreat":
        if swapping:
            return True
        return friendly > 0 and enemies == 0
    if at == "move":
        if enemies > 0:
            return False
        return True
    return False


def _reconcile_hex_control(
    conn: psycopg.Connection, match_id: UUID, turn: int, affected_hexes: list[Any]
) -> None:
    seen: set[tuple[int, int]] = set()
    for item in affected_hexes or []:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        q, r = int(item[0]), int(item[1])
        if (q, r) in seen:
            continue
        seen.add((q, r))
        # alive occupants by slot
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT slot, COUNT(*) AS cnt
                FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE
                GROUP BY slot
                """,
                (match_id, q, r),
            )
            rows = cur.fetchall()
        counts = {int(s): int(c) for (s, c) in rows}
        total = sum(counts.values())
        new_owner: int | None
        if len(counts) == 1:
            new_owner = next(iter(counts.keys()))
        else:
            # none or contested/multi-slot occupancy -> no single controller
            new_owner = None

        with conn.cursor() as cur:
            cur.execute(
                "SELECT owner_slot FROM hex_state WHERE match_id=%s AND q=%s AND r=%s FOR UPDATE",
                (match_id, q, r),
            )
            row = cur.fetchone()
            if row is None:
                continue
            old_owner = row[0]
            old_owner_i = int(old_owner) if old_owner is not None else None

        # update owner/counters if changed
        if old_owner_i != new_owner:
            # adjust counters
            if old_owner_i is not None:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE owned_hex_counters
                        SET owned_hexes = GREATEST(owned_hexes - 1, 0)
                        WHERE match_id=%s AND slot=%s
                        """,
                        (match_id, old_owner_i),
                    )
            if new_owner is not None:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE owned_hex_counters
                        SET owned_hexes = owned_hexes + 1
                        WHERE match_id=%s AND slot=%s
                        """,
                        (match_id, new_owner),
                    )
            # tenure reset on loss/change of control
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM entrenchment_tenure WHERE match_id=%s AND q=%s AND r=%s",
                    (match_id, q, r),
                )
            if new_owner is not None:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO entrenchment_tenure (
                            match_id, q, r, controlling_slot, control_start_turn
                        )
                        VALUES (%s,%s,%s,%s,%s)
                        ON CONFLICT (match_id, q, r, controlling_slot)
                        DO UPDATE SET control_start_turn = EXCLUDED.control_start_turn
                        """,
                        (match_id, q, r, new_owner, turn),
                    )
        else:
            # if newly controlled (e.g. was null) ensure tenure exists
            if new_owner is not None:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT 1 FROM entrenchment_tenure
                        WHERE match_id=%s AND q=%s AND r=%s AND controlling_slot=%s
                        """,
                        (match_id, q, r, new_owner),
                    )
                    if cur.fetchone() is None:
                        cur.execute(
                            """
                            INSERT INTO entrenchment_tenure (
                                match_id, q, r, controlling_slot, control_start_turn
                            )
                            VALUES (%s,%s,%s,%s,%s)
                            """,
                            (match_id, q, r, new_owner, turn),
                        )
            else:
                # no controller -> no tenure
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM entrenchment_tenure WHERE match_id=%s AND q=%s AND r=%s",
                        (match_id, q, r),
                    )

        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE hex_state
                SET owner_slot=%s, troop_count=%s, updated_turn=%s
                WHERE match_id=%s AND q=%s AND r=%s
                """,
                (new_owner, total, turn, match_id, q, r),
            )


def _progress_snapshot(conn: psycopg.Connection, match_id: UUID) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT q,r,owner_slot FROM hex_state WHERE match_id=%s ORDER BY q,r",
            (match_id,),
        )
        owners = [(int(r[0]), int(r[1]), r[2]) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT slot, COUNT(*) FROM troops
            WHERE match_id=%s AND alive=TRUE GROUP BY slot ORDER BY slot
            """,
            (match_id,),
        )
        troops = [(int(r[0]), int(r[1])) for r in cur.fetchall()]
        cur.execute(
            "SELECT slot,q,r FROM designated_capitals WHERE match_id=%s ORDER BY slot",
            (match_id,),
        )
        caps = [(int(r[0]), int(r[1]), int(r[2])) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT slot, COALESCE(eliminated,FALSE), eliminated_by_slot
            FROM match_players WHERE match_id=%s ORDER BY slot
            """,
            (match_id,),
        )
        elim = [(int(r[0]), bool(r[1]), r[2]) for r in cur.fetchall()]
    return {"owners": owners, "troops": troops, "caps": caps, "elim": elim}


def _no_progress_threshold(conn: psycopg.Connection, match_id: UUID) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(no_progress_threshold, 50) FROM matches WHERE match_id=%s",
            (match_id,),
        )
        row = cur.fetchone()
    return int(row[0]) if row and row[0] is not None else 50


def _set_no_progress(conn: psycopg.Connection, match_id: UUID, value: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE matches SET no_progress_turns=%s, updated_at=%s WHERE match_id=%s",
            (int(value), _utcnow(), match_id),
        )


def _credit_elimination(
    conn: psycopg.Connection,
    match_id: UUID,
    eliminated_slot: int,
    turn: int,
    *,
    exclude: set[int] | None = None,
) -> int | None:
    # Deterministic v1: sole other alive opponent in 2p; else opponent with most alive
    # troops on eliminated player's capital, tiebreak by most alive troops overall, then
    # lowest slot.
    excluded = set(exclude or ())
    excluded.add(eliminated_slot)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT slot FROM match_players
            WHERE match_id=%s AND COALESCE(eliminated,FALSE)=FALSE
            ORDER BY slot
            """,
            (match_id,),
        )
        alive = [int(r[0]) for r in cur.fetchall() if int(r[0]) not in excluded]
    if len(alive) == 1:
        return alive[0]
    if not alive:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT q,r FROM designated_capitals WHERE match_id=%s AND slot=%s",
            (match_id, eliminated_slot),
        )
        cap = cur.fetchone()
    cap_q, cap_r = (int(cap[0]), int(cap[1])) if cap else (None, None)
    scores: list[tuple[int, int, int]] = []  # (-on_cap, -alive_total, slot)
    for s in alive:
        on_cap = 0
        if cap_q is not None:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM troops
                    WHERE match_id=%s AND slot=%s AND alive=TRUE AND q=%s AND r=%s
                    """,
                    (match_id, s, cap_q, cap_r),
                )
                row = cur.fetchone()
                on_cap = int(row[0]) if row else 0
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM troops WHERE match_id=%s AND slot=%s AND alive=TRUE",
                (match_id, s),
            )
            row = cur.fetchone()
            total = int(row[0]) if row else 0
        scores.append((-on_cap, -total, s))
    scores.sort()
    return scores[0][2] if scores else None


def _apply_no_progress_stalemate(
    conn: psycopg.Connection, match_id: UUID, turn: int
) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(no_progress_turns, 0), COALESCE(no_progress_threshold, 50)
            FROM matches WHERE match_id=%s
            """,
            (match_id,),
        )
        row = cur.fetchone()
    npt = int(row[0]) if row else 0
    thr = int(row[1]) if row else 50
    if npt < thr:
        return None

    # candidates: players with >=1 alive troop
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT mp.slot, COUNT(t.troop_id) AS alive
            FROM match_players mp
            LEFT JOIN troops t ON t.match_id=mp.match_id AND t.slot=mp.slot AND t.alive=TRUE
            WHERE mp.match_id=%s
            GROUP BY mp.slot
            """,
            (match_id,),
        )
        alive_counts = {int(r[0]): int(r[1]) for r in cur.fetchall()}
    candidates = [s for s, c in alive_counts.items() if c > 0]
    if not candidates:
        now = _utcnow()
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE matches SET state='FINISHED', result='draw', winner_slot=NULL,
                end_reason='no_progress_tiebreaker', finished_at=%s, updated_at=%s WHERE match_id=%s
                """,
                (now, now, match_id),
            )
        return {"winner": None, "draw": True, "end_reason": "no_progress_tiebreaker"}

    with conn.cursor() as cur:
        cur.execute(
            "SELECT slot, COALESCE(owned_hexes,0) FROM owned_hex_counters WHERE match_id=%s",
            (match_id,),
        )
        owned = {int(r[0]): int(r[1]) for r in cur.fetchall()}
        cur.execute("SELECT slot,q,r FROM designated_capitals WHERE match_id=%s", (match_id,))
        caps = [(int(r[0]), int(r[1]), int(r[2])) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT eliminated_by_slot, COUNT(*) FROM match_players
            WHERE match_id=%s AND COALESCE(eliminated,FALSE)=TRUE AND eliminated_by_slot IS NOT NULL
            GROUP BY eliminated_by_slot
            """,
            (match_id,),
        )
        credits = {int(r[0]): int(r[1]) for r in cur.fetchall()}

    def occupied_caps(slot: int) -> int:
        n = 0
        for _, cq, cr in caps:
            with conn.cursor() as c2:
                c2.execute(
                    """
                    SELECT 1 FROM troops
                    WHERE match_id=%s AND slot=%s AND alive=TRUE AND q=%s AND r=%s
                    LIMIT 1
                    """,
                    (match_id, slot, cq, cr),
                )
                if c2.fetchone():
                    n += 1
        return n

    ranked = []
    for s in candidates:
        ranked.append(
            (
                -owned.get(s, 0),
                -alive_counts.get(s, 0),
                -occupied_caps(s),
                -credits.get(s, 0),
                s,
            )
        )
    ranked.sort()
    top = ranked[0]
    # check if uniquely best on 4 levels
    tied = [r for r in ranked if r[:4] == top[:4]]
    now = _utcnow()
    if len(tied) == 1:
        winner = top[4]
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE matches SET state='FINISHED', result='win', winner_slot=%s,
                end_reason='no_progress_tiebreaker', finished_at=%s, updated_at=%s WHERE match_id=%s
                """,
                (winner, now, now, match_id),
            )
        return {"winner": winner, "draw": False, "end_reason": "no_progress_tiebreaker"}
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE matches SET state='FINISHED', result='draw', winner_slot=NULL,
            end_reason='no_progress_tiebreaker', finished_at=%s, updated_at=%s WHERE match_id=%s
            """,
            (now, now, match_id),
        )
    return {"winner": None, "draw": True, "end_reason": "no_progress_tiebreaker"}


def resolve_turn_if_ready(
    conn: psycopg.Connection, match_id: UUID, *, force_deadline: bool = False
) -> bool:
    """Advance turn if deadline passed or all players done. Returns True if advanced."""
    start = _time.perf_counter()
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

        structlog.contextvars.bind_contextvars(match_id=str(match_id), turn=turn)
        logger.info("turn.resolve.start", match_id=str(match_id), turn=turn)
        snap_before = _progress_snapshot(conn, match_id)
        _materialize_default_intents(conn, match_id, turn)
        effects = _apply_noncombat_resolution(
            conn, match_id, turn, turn_seed=match.get("current_turn_seed")
        )
        combat = combat_svc.resolve_pending_contests_for_turn(
            conn, match_id=match_id, turn=turn, turn_seed=match.get("current_turn_seed")
        )
        combat_results = combat["results"]
        if isinstance(effects, dict):
            effects["combat"] = combat_results
        # reconcile ownership/tenure for hexes affected this turn (basic M5/M6 groundwork)
        affected = effects.get("affected_hexes", []) if isinstance(effects, dict) else []
        affected = list(affected) + list(combat.get("affected_hexes", []))
        _reconcile_hex_control(conn, match_id, turn, affected)
        economy = _apply_economy_and_victory(conn, match_id, turn)
        if isinstance(effects, dict):
            effects["economy"] = economy
        # if match finished, do not advance to next turn window
        if economy.get("winner") is not None or economy.get("draw"):
            _set_no_progress(conn, match_id, 0)
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE matches SET end_reason=COALESCE(end_reason,'normal') WHERE match_id=%s",
                    (match_id,),
                )
            if deadline is not None:
                punctual = 1.0 if _utcnow() <= deadline + timedelta(seconds=5) else 0.0
                metrics.TURN_RESOLUTION_PUNCTUALITY_RATIO.labels(match_id=str(match_id)).set(punctual)
            metrics.TURN_DURATION_SECONDS.labels(match_id=str(match_id)).observe(
                _time.perf_counter() - start
            )
            return True

        snap_after = _progress_snapshot(conn, match_id)
        npt = 0 if snap_after != snap_before else (int(match.get("no_progress_turns") or 0) + 1)
        _set_no_progress(conn, match_id, npt)
        stalemate = _apply_no_progress_stalemate(conn, match_id, turn)
        if isinstance(effects, dict):
            effects["no_progress_turns"] = npt
            if stalemate:
                effects["stalemate"] = stalemate
        if stalemate:
            if deadline is not None:
                punctual = 1.0 if _utcnow() <= deadline + timedelta(seconds=5) else 0.0
                metrics.TURN_RESOLUTION_PUNCTUALITY_RATIO.labels(match_id=str(match_id)).set(punctual)
            metrics.TURN_DURATION_SECONDS.labels(match_id=str(match_id)).observe(
                _time.perf_counter() - start
            )
            return True
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO turn_deltas (match_id, turn_number, delta)
                VALUES (%s, %s, %s::jsonb)
                ON CONFLICT DO NOTHING
                """,
                (
                    match_id,
                    turn,
                    json.dumps({"turn": turn, "resolved": True, "effects": effects}),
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
        if deadline is not None:
            punctual = 1.0 if _utcnow() <= deadline + timedelta(seconds=5) else 0.0
            metrics.TURN_RESOLUTION_PUNCTUALITY_RATIO.labels(match_id=str(match_id)).set(punctual)
        metrics.TURN_DURATION_SECONDS.labels(match_id=str(match_id)).observe(
            _time.perf_counter() - start
        )
        return True


def maybe_auto_resolve(conn: psycopg.Connection, match_id: UUID) -> bool:
    try:
        return resolve_turn_if_ready(conn, match_id)
    except Exception:
        logger.exception("turn.resolve.failure", match_id=str(match_id))
        metrics.ERRORS_TOTAL.labels(match_id=str(match_id), kind="turn_resolution_failure").inc()
        return False


def _apply_economy_and_victory(
    conn: psycopg.Connection, match_id: UUID, turn: int
) -> dict[str, Any]:
    """Apply basic income, spawning, elimination, and victory (M6 subset)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT mp.slot
            FROM match_players mp
            WHERE mp.match_id=%s AND COALESCE(mp.eliminated, FALSE)=FALSE
            ORDER BY mp.slot
            """,
            (match_id,),
        )
        slots = [int(r["slot"]) for r in cur.fetchall()]
    if not slots:
        return {"income": {}, "eliminated": [], "winner": None, "draw": False}

    # 2-player mutual capital swap (end of resolution, before income)
    swapped = False
    if len(slots) == 2:
        a, b = slots[0], slots[1]
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT slot, q, r FROM designated_capitals WHERE match_id=%s AND slot IN (%s,%s)",
                (match_id, a, b),
            )
            caps = {int(r["slot"]): (int(r["q"]), int(r["r"])) for r in cur.fetchall()}
        if a in caps and b in caps:
            cap_a, cap_b = caps[a], caps[b]
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1 FROM troops
                    WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot=%s
                    LIMIT 1
                    """,
                    (match_id, cap_b[0], cap_b[1], a),
                )
                a_on_b = cur.fetchone() is not None
                cur.execute(
                    """
                    SELECT 1 FROM troops
                    WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot=%s
                    LIMIT 1
                    """,
                    (match_id, cap_a[0], cap_a[1], b),
                )
                b_on_a = cur.fetchone() is not None
            if a_on_b and b_on_a:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE designated_capitals
                        SET q=%s, r=%s, updated_turn=%s
                        WHERE match_id=%s AND slot=%s
                        """,
                        (cap_b[0], cap_b[1], turn, match_id, a),
                    )
                    cur.execute(
                        """
                        UPDATE designated_capitals
                        SET q=%s, r=%s, updated_turn=%s
                        WHERE match_id=%s AND slot=%s
                        """,
                        (cap_a[0], cap_a[1], turn, match_id, b),
                    )
                swapped = True

    income_by_slot: dict[int, int] = {}
    for slot in slots:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT owned_hexes FROM owned_hex_counters WHERE match_id=%s AND slot=%s",
                (match_id, slot),
            )
            row = cur.fetchone()
        owned = int(row[0]) if row else 0

        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT q, r FROM designated_capitals WHERE match_id=%s AND slot=%s",
                (match_id, slot),
            )
            cap = cur.fetchone()
        if not cap:
            income_by_slot[slot] = 0
            continue
        cq, cr = int(cap["q"]), int(cap["r"])
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot <> %s
                LIMIT 1
                """,
                (match_id, cq, cr, slot),
            )
            enemy_present = cur.fetchone() is not None
        if enemy_present:
            income_by_slot[slot] = 0
            continue

        income = 1 + (owned // 3)
        for i in range(1, income + 1):
            troop_id = f"t_s{slot}_inc_t{turn}_{i}"
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO troops (match_id, troop_id, slot, q, r, alive, spawned_turn)
                    VALUES (%s,%s,%s,%s,%s,TRUE,%s)
                    ON CONFLICT (match_id, troop_id) DO NOTHING
                    """,
                    (match_id, troop_id, slot, cq, cr, turn),
                )
        income_by_slot[slot] = income
        _reconcile_hex_control(conn, match_id, turn, [[cq, cr]])

    eliminated_now: list[int] = []
    for slot in slots:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM troops WHERE match_id=%s AND slot=%s AND alive=TRUE",
                (match_id, slot),
            )
            row = cur.fetchone()
        alive = int(row[0]) if row else 0
        if alive == 0:
            eliminated_now.append(slot)

    credits: dict[int, int | None] = {}
    for slot in eliminated_now:
        credits[slot] = _credit_elimination(conn, match_id, slot, turn, exclude=set(eliminated_now))
    for slot in eliminated_now:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE match_players
                SET eliminated=TRUE, eliminated_turn=%s, eliminated_by_slot=%s
                WHERE match_id=%s AND slot=%s
                """,
                (turn, credits.get(slot), match_id, slot),
            )

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT mp.slot
            FROM match_players mp
            WHERE match_id=%s AND COALESCE(mp.eliminated,FALSE)=FALSE
            ORDER BY mp.slot
            """,
            (match_id,),
        )
        remaining = [int(r["slot"]) for r in cur.fetchall()]

    winner = None
    draw = False
    finished = False
    if len(remaining) == 1:
        winner = remaining[0]
        finished = True
    elif len(remaining) == 0 and len(slots) > 0:
        draw = True
        finished = True

    if finished:
        now = _utcnow()
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE matches
                SET state='FINISHED', finished_at=%s, winner_slot=%s,
                    result=%s, updated_at=%s
                WHERE match_id=%s
                """,
                (now, winner, ("draw" if draw else "win"), now, match_id),
            )

    return {
        "income": income_by_slot,
        "eliminated": eliminated_now,
        "winner": winner,
        "draw": draw,
        "capital_swap_2p": swapped,
    }
