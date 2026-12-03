"""Combat services: staged contests and steps (M5, design decision 37).

Combat that depends on evolving state — contested-entry pairings (5.7) and
multi-attacker-into-occupied-hex sub-resolutions (5.8) — is resolved as ordered,
server-tracked combat steps:

- Formation happens when move actions are accepted during the window, so attack
  units and contests are addressable by the dice/assignment endpoints in-window.
- Each step rolls one die per troop actually committed/present at that step,
  derived deterministically from the turn seed (+ match/turn/contest/step/side).
- The step's side(s) submit index-only injective assignments; outcomes/losses
  apply per step before the next step is exposed.
- Timeout/forfeit applies per pending step at window close: an occupied
  sub-resolution without the attacker's assignment is repelled; a contested
  pairing side without an assignment forfeits that pairing (loses
  min(committed_self, committed_opponent) troops).
"""

from __future__ import annotations

import hashlib
import json
import random
import secrets
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from mountain_wars import metrics
from mountain_wars.services.matches import ServiceError


def _derived_rng(seed: int | None, *parts: Any) -> random.Random:
    base = str(seed if seed is not None else 0)
    text = "|".join([base] + [str(p) for p in parts])
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big", signed=False))


def roll_dice(
    seed: int | None,
    match_id: UUID,
    turn: int,
    contest_id: str,
    step_index: int,
    side: str,
    count: int,
) -> list[int]:
    """Deterministic per-step dice: seed + match/turn/contest/step/side/count."""
    rng = _derived_rng(seed, match_id, turn, contest_id, step_index, side, count)
    return [rng.randint(1, 6) for _ in range(count)]


def new_contest_id() -> str:
    return f"cst_{secrets.token_hex(4)}"


def _derived_turn_seed(conn: psycopg.Connection, match_id: UUID) -> int | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT current_turn_seed, initial_seed FROM matches WHERE match_id=%s",
            (match_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    seed = row[0] if row[0] is not None else row[1]
    return int(seed) if seed is not None else None


# ---------------------------------------------------------------------------
# Formation (during the action window)
# ---------------------------------------------------------------------------


def _active_contest_for_target(
    conn: psycopg.Connection, match_id: UUID, turn: int, dest: tuple[int, int]
) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT * FROM combat_contests
            WHERE match_id=%s AND turn_number=%s AND target_q=%s AND target_r=%s
              AND status='active'
            ORDER BY contest_id
            LIMIT 1
            """,
            (match_id, turn, dest[0], dest[1]),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def _create_contest(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    kind: str,
    dest: tuple[int, int],
) -> dict[str, Any]:
    contest_id = new_contest_id()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO combat_contests
                (match_id, turn_number, contest_id, kind, target_q, target_r)
            VALUES (%s,%s,%s,%s,%s,%s)
            """,
            (match_id, turn, contest_id, kind, dest[0], dest[1]),
        )
    return _get_contest(conn, match_id, contest_id)


def _origins_for_troops(
    conn: psycopg.Connection, match_id: UUID, troop_ids: list[str]
) -> dict[str, tuple[int, int]]:
    if not troop_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT troop_id, q, r FROM troops WHERE match_id=%s AND troop_id = ANY(%s)",
            (match_id, troop_ids),
        )
        rows = cur.fetchall()
    return {str(r[0]): (int(r[1]), int(r[2])) for r in rows}


def _entrant_moves_for_dest(
    conn: psycopg.Connection, match_id: UUID, turn: int, dest: tuple[int, int]
) -> list[tuple[int, str]]:
    """Accepted move intents this turn targeting dest: [(slot, troop_id), ...]."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT slot, troop_id, payload FROM intents
            WHERE match_id=%s AND turn_number=%s AND action_type='move' AND status='accepted'
            """,
            (match_id, turn),
        )
        rows = cur.fetchall()
    out: list[tuple[int, str]] = []
    for r in rows:
        payload = r.get("payload")
        if not isinstance(payload, dict):
            continue
        to = payload.get("to")
        if not isinstance(to, dict):
            continue
        if to.get("q") == dest[0] and to.get("r") == dest[1]:
            out.append((int(r["slot"]), str(r["troop_id"])))
    return out


def _find_or_create_attack(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    slot: int,
    dest: tuple[int, int],
    kind: str,
    contest_id: str,
    defender_slot: int | None,
    troop_ids: list[str],
    origins: dict[str, tuple[int, int]],
) -> str:
    """Find-or-create the attack unit for (contest, slot), pooling troop_ids into it.

    A new attack row is created when the existing unit for this slot already left
    ``awaiting_assignment`` (its step resolved mid-window).
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, status FROM attacks
            WHERE match_id=%s AND turn_number=%s AND attacker_slot=%s
              AND target_q=%s AND target_r=%s AND kind=%s
            ORDER BY attack_id
            """,
            (match_id, turn, slot, dest[0], dest[1], kind),
        )
        rows = [dict(r) for r in cur.fetchall()]
    attack_id: str | None = None
    for r in rows:
        if r["status"] == "awaiting_assignment":
            attack_id = str(r["attack_id"])
            break
    if attack_id is None:
        attack_id = f"atk_{secrets.token_hex(4)}"
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO attacks (
                    match_id, turn_number, attack_id, attacker_slot, defender_slot,
                    target_q, target_r, kind, status, contest_id
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'awaiting_assignment',%s)
                """,
                (
                    match_id,
                    turn,
                    attack_id,
                    slot,
                    defender_slot,
                    dest[0],
                    dest[1],
                    kind,
                    contest_id,
                ),
            )
    with conn.cursor() as cur:
        for tid in troop_ids:
            oq, orr = origins.get(tid, dest)
            cur.execute(
                """
                INSERT INTO attack_troops (match_id, attack_id, troop_id, slot, origin_q, origin_r)
                VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT (match_id, attack_id, troop_id) DO NOTHING
                """,
                (match_id, attack_id, tid, slot, oq, orr),
            )
    return attack_id


def form_attack_for_move(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    slot: int,
    troop_ids: list[str],
    dest: tuple[int, int],
    turn_seed: int | None,
) -> None:
    """Materialize attack/contest state for an accepted move action (decision 37).

    Classification uses current occupancy; moves do not apply mid-window, so this
    equals start-of-turn state unless an earlier staged step already resolved at
    the destination (late entrants then address the resulting state).
    """
    troop_ids = [str(t) for t in troop_ids]
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT slot FROM troops
            WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot <> %s
            GROUP BY slot ORDER BY slot
            """,
            (match_id, dest[0], dest[1], slot),
        )
        enemy_slots = [int(r[0]) for r in cur.fetchall()]
    contest = _active_contest_for_target(conn, match_id, turn, dest)
    if contest is not None:
        kind = str(contest["kind"])
    elif enemy_slots:
        kind = "occupied"
    else:
        kind = "contested_entry"

    if kind == "occupied":
        if contest is None:
            contest = _create_contest(
                conn, match_id=match_id, turn=turn, kind=kind, dest=dest
            )
        _find_or_create_attack(
            conn,
            match_id=match_id,
            turn=turn,
            slot=slot,
            dest=dest,
            kind=kind,
            contest_id=str(contest["contest_id"]),
            defender_slot=enemy_slots[0] if enemy_slots else None,
            troop_ids=troop_ids,
            origins=_origins_for_troops(conn, match_id, troop_ids),
        )
        _reset_pending_steps(conn, match_id=match_id, contest=contest)
        _ensure_pending_step(
            conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
        )
        return

    # contested entry into an (still) unoccupied hex
    if contest is None:
        entrants = _entrant_moves_for_dest(conn, match_id=match_id, turn=turn, dest=dest)
        entrant_slots = sorted({s for s, _ in entrants} | {slot})
        if len(entrant_slots) < 2:
            return  # single entrant: plain move (applied at resolution)
        contest = _create_contest(
            conn, match_id=match_id, turn=turn, kind=kind, dest=dest
        )
        for eslot in entrant_slots:
            etids = [tid for (s, tid) in entrants if s == eslot]
            if eslot == slot:
                etids = list(dict.fromkeys(etids + troop_ids))
            # only troops still alive pool into the contest
            alive_ids = _alive_of(conn, match_id, etids)
            if not alive_ids:
                continue
            _find_or_create_attack(
                conn,
                match_id=match_id,
                turn=turn,
                slot=eslot,
                dest=dest,
                kind=kind,
                contest_id=str(contest["contest_id"]),
                defender_slot=None,
                troop_ids=alive_ids,
                origins=_origins_for_troops(conn, match_id, alive_ids),
            )
    else:
        alive_ids = _alive_of(conn, match_id, troop_ids)
        if alive_ids:
            _find_or_create_attack(
                conn,
                match_id=match_id,
                turn=turn,
                slot=slot,
                dest=dest,
                kind=kind,
                contest_id=str(contest["contest_id"]),
                defender_slot=None,
                troop_ids=alive_ids,
                origins=_origins_for_troops(conn, match_id, alive_ids),
            )
    _reset_pending_steps(conn, match_id=match_id, contest=contest)
    _ensure_pending_step(
        conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
    )


def _reset_pending_steps(
    conn: psycopg.Connection, *, match_id: UUID, contest: dict[str, Any]
) -> None:
    """Drop the contest's still-awaiting steps so the next one re-materializes.

    Steps always materialize for the lowest attacker slot / pair that has not yet
    had a step, so the sequence stays in deterministic slot order (5.8) regardless
    of declaration order. Pending steps hold no final assignments — occupied steps
    resolve on submission — and dice derive deterministically from the turn seed,
    so dropping and re-deriving is safe when the participant set changes.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM combat_steps
            WHERE match_id=%s AND contest_id=%s AND status='awaiting_assignment'
            """,
            (match_id, str(contest["contest_id"])),
        )


def _alive_of(conn: psycopg.Connection, match_id: UUID, troop_ids: list[str]) -> list[str]:
    if not troop_ids:
        return []
    with conn.cursor() as cur:
        cur.execute(
            "SELECT troop_id FROM troops WHERE match_id=%s AND troop_id = ANY(%s) AND alive=TRUE",
            (match_id, troop_ids),
        )
        return [str(r[0]) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Steps: materialization
# ---------------------------------------------------------------------------


def _get_contest(conn: psycopg.Connection, match_id: UUID, contest_id: str) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT * FROM combat_contests WHERE match_id=%s AND contest_id=%s",
            (match_id, contest_id),
        )
        row = cur.fetchone()
    if not row:
        raise ServiceError(404, "not_found", "Contest not found")
    return dict(row)


def _get_step(
    conn: psycopg.Connection, *, match_id: UUID, contest_id: str, step_index: int
) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT * FROM combat_steps
            WHERE match_id=%s AND contest_id=%s AND step_index=%s
            """,
            (match_id, contest_id, step_index),
        )
        row = cur.fetchone()
    if not row:
        raise ServiceError(404, "not_found", "Combat step not found")
    return dict(row)


def _committed_troops_for_slot(
    conn: psycopg.Connection, match_id: UUID, contest_id: str, slot: int
) -> list[dict[str, Any]]:
    """Alive committed troops (with origins) of a participant's attack units."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT at.troop_id, at.origin_q, at.origin_r FROM attack_troops at
            JOIN attacks a ON a.match_id=at.match_id AND a.attack_id=at.attack_id
            JOIN troops t ON t.match_id=at.match_id AND t.troop_id=at.troop_id
            WHERE at.match_id=%s AND a.contest_id=%s AND a.attacker_slot=%s AND t.alive=TRUE
            ORDER BY at.troop_id
            """,
            (match_id, contest_id, slot),
        )
        return [dict(r) for r in cur.fetchall()]


def _next_step_index(conn: psycopg.Connection, match_id: UUID, contest_id: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(MAX(step_index), -1) FROM combat_steps
            WHERE match_id=%s AND contest_id=%s
            """,
            (match_id, contest_id),
        )
        row = cur.fetchone()
    if not row:
        return 0
    return int(row[0]) + 1


def _ensure_pending_step(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    contest: dict[str, Any],
    turn_seed: int | None,
) -> dict[str, Any] | None:
    """Return the contest's awaiting step, materializing the next one if needed."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT * FROM combat_steps
            WHERE match_id=%s AND contest_id=%s AND status='awaiting_assignment'
            ORDER BY step_index
            LIMIT 1
            """,
            (match_id, str(contest["contest_id"])),
        )
        pending = cur.fetchone()
    if pending:
        return dict(pending)
    if str(contest["kind"]) == "occupied":
        return _materialize_occupied_step(
            conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
        )
    return _materialize_contested_step(
        conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
    )


def _materialize_occupied_step(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    contest: dict[str, Any],
    turn_seed: int | None,
) -> dict[str, Any] | None:
    contest_id = str(contest["contest_id"])
    target = (int(contest["target_q"]), int(contest["target_r"]))
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, attacker_slot FROM attacks
            WHERE match_id=%s AND contest_id=%s
            ORDER BY attacker_slot, attack_id
            """,
            (match_id, contest_id),
        )
        atk_rows = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "SELECT side_a_slot FROM combat_steps WHERE match_id=%s AND contest_id=%s",
            (match_id, contest_id),
        )
        done_slots = {int(r["side_a_slot"]) for r in cur.fetchall()}
    for row in atk_rows:
        a_slot = int(row["attacker_slot"])
        if a_slot in done_slots:
            continue
        committed = _committed_troops_for_slot(conn, match_id, contest_id, a_slot)
        if not committed:
            # attacker wiped before acting: repel the unit and continue
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE attacks SET status='repelled' WHERE match_id=%s AND attack_id=%s",
                    (match_id, str(row["attack_id"])),
                )
            continue
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT slot, COUNT(*) FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE
                GROUP BY slot ORDER BY slot
                """,
                (match_id, target[0], target[1]),
            )
            occ = {int(r[0]): int(r[1]) for r in cur.fetchall()}
        defender_slots = [s for s in occ if s != a_slot]
        b_slot = defender_slots[0] if defender_slots else None
        def_count = sum(occ[s] for s in defender_slots)
        idx = _next_step_index(conn, match_id, contest_id)
        dice_a = roll_dice(
            turn_seed, match_id, turn, contest_id, idx, "a", len(committed)
        )
        dice_b = roll_dice(turn_seed, match_id, turn, contest_id, idx, "b", def_count)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO combat_steps (
                    match_id, contest_id, step_index, kind, side_a_slot, side_b_slot,
                    requires_b_assignment, dice_a, dice_b, committed_a, committed_b
                ) VALUES (%s,%s,%s,'occupied',%s,%s,FALSE,%s::jsonb,%s::jsonb,%s,%s)
                """,
                (
                    match_id,
                    contest_id,
                    idx,
                    a_slot,
                    b_slot,
                    json.dumps(dice_a),
                    json.dumps(dice_b),
                    len(committed),
                    def_count,
                ),
            )
        return _get_step(conn, match_id=match_id, contest_id=contest_id, step_index=idx)
    return None


def _materialize_contested_step(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    contest: dict[str, Any],
    turn_seed: int | None,
) -> dict[str, Any] | None:
    contest_id = str(contest["contest_id"])
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT DISTINCT attacker_slot FROM attacks
            WHERE match_id=%s AND contest_id=%s
            ORDER BY attacker_slot
            """,
            (match_id, contest_id),
        )
        participants = [int(r["attacker_slot"]) for r in cur.fetchall()]
    if len(participants) < 2:
        return None
    committed = {
        s: _committed_troops_for_slot(conn, match_id, contest_id, s)
        for s in participants
    }
    with conn.cursor() as cur:
        cur.execute(
            "SELECT side_a_slot, side_b_slot FROM combat_steps WHERE match_id=%s AND contest_id=%s",
            (match_id, contest_id),
        )
        done_pairs = {(int(r[0]), int(r[1])) for r in cur.fetchall()}
    for i, sa in enumerate(participants):
        for sb in participants[i + 1 :]:
            if (sa, sb) in done_pairs:
                continue
            ta, tb = committed.get(sa, []), committed.get(sb, [])
            if not ta or not tb:
                continue  # a side already out of the contest: pair skipped
            idx = _next_step_index(conn, match_id, contest_id)
            dice_a = roll_dice(
                turn_seed, match_id, turn, contest_id, idx, "a", len(ta)
            )
            dice_b = roll_dice(
                turn_seed, match_id, turn, contest_id, idx, "b", len(tb)
            )
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO combat_steps (
                        match_id, contest_id, step_index, kind, side_a_slot, side_b_slot,
                        requires_b_assignment, dice_a, dice_b, committed_a, committed_b
                    ) VALUES (%s,%s,%s,'contested_pair',%s,%s,TRUE,%s::jsonb,%s::jsonb,%s,%s)
                    """,
                    (
                        match_id,
                        contest_id,
                        idx,
                        sa,
                        sb,
                        json.dumps(dice_a),
                        json.dumps(dice_b),
                        len(ta),
                        len(tb),
                    ),
                )
            return _get_step(conn, match_id=match_id, contest_id=contest_id, step_index=idx)
    return None


# ---------------------------------------------------------------------------
# Steps: resolution
# ---------------------------------------------------------------------------


def _resolve_step(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    contest: dict[str, Any],
    step: dict[str, Any],
    pairs_a: list[tuple[int, int]] | None = None,
    pairs_b: list[tuple[int, int]] | None = None,
    forfeit_a: bool = False,
    forfeit_b: bool = False,
) -> dict[str, Any]:
    """Apply one combat step and advance the contest (materialize next / finalize)."""
    kind = str(step["kind"])
    contest_id = str(contest["contest_id"])
    step_index = int(step["step_index"])
    dice_a = [int(v) for v in (step["dice_a"] or [])]
    dice_b = [int(v) for v in (step["dice_b"] or [])]
    target = (int(contest["target_q"]), int(contest["target_r"]))
    affected: set[tuple[int, int]] = set()

    if kind == "occupied":
        outcome = _resolve_occupied_step(
            conn,
            match_id=match_id,
            turn=turn,
            contest_id=contest_id,
            step=step,
            target=target,
            dice_a=dice_a,
            dice_b=dice_b,
            pairs_a=pairs_a or [],
            forfeit_a=forfeit_a,
            affected=affected,
        )
        status = "repelled" if forfeit_a else "resolved"
        if forfeit_a:
            metrics.TIMEOUTS_TOTAL.labels(match_id=str(match_id), kind="assignment_forfeit").inc()
            metrics.REPELS_TOTAL.labels(match_id=str(match_id)).inc()
    else:
        outcome = _resolve_contested_pair_step(
            conn,
            match_id=match_id,
            contest_id=contest_id,
            step=step,
            dice_a=dice_a,
            dice_b=dice_b,
            pairs_a=pairs_a or [],
            pairs_b=pairs_b or [],
            forfeit_a=forfeit_a,
            forfeit_b=forfeit_b,
        )
        status = "forfeited" if (forfeit_a or forfeit_b) else "resolved"
        if forfeit_a or forfeit_b:
            metrics.TIMEOUTS_TOTAL.labels(match_id=str(match_id), kind="assignment_forfeit").inc()

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE combat_steps
            SET pairs_a=%s::jsonb, pairs_b=%s::jsonb, status=%s, outcome=%s::jsonb,
                resolved_at=NOW()
            WHERE match_id=%s AND contest_id=%s AND step_index=%s
            """,
            (
                json.dumps([list(p) for p in (pairs_a or [])]),
                json.dumps([list(p) for p in (pairs_b or [])]),
                status,
                json.dumps(outcome),
                match_id,
                contest_id,
                step_index,
            ),
        )

    # advance: materialize the next step or finalize the contest
    next_step = _materialize_next_for(
        conn,
        match_id=match_id,
        turn=turn,
        contest=contest,
        turn_seed=_derived_turn_seed(conn, match_id),
    )
    if next_step is None:
        _finalize_contest(conn, match_id=match_id, turn=turn, contest=contest)
    return {
        "contest_id": contest_id,
        "step_index": step_index,
        "kind": kind,
        "status": status,
        "outcome": outcome,
        "affected": sorted(affected),
    }


def _materialize_next_for(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    contest: dict[str, Any],
    turn_seed: int | None,
) -> dict[str, Any] | None:
    if str(contest["kind"]) == "occupied":
        return _materialize_occupied_step(
            conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
        )
    return _materialize_contested_step(
        conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
    )


def _resolve_occupied_step(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    contest_id: str,
    step: dict[str, Any],
    target: tuple[int, int],
    dice_a: list[int],
    dice_b: list[int],
    pairs_a: list[tuple[int, int]],
    forfeit_a: bool,
    affected: set[tuple[int, int]],
) -> dict[str, Any]:
    a_slot = int(step["side_a_slot"])
    b_slot = int(step["side_b_slot"]) if step["side_b_slot"] is not None else None
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id FROM attacks
            WHERE match_id=%s AND contest_id=%s AND attacker_slot=%s
            ORDER BY attack_id LIMIT 1
            """,
            (match_id, contest_id, a_slot),
        )
        arow = cur.fetchone()
    attack_id = str(arow["attack_id"]) if arow else None
    atk_troops = _committed_troops_for_slot(conn, match_id, contest_id, a_slot)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT troop_id FROM troops
            WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE AND slot <> %s
            ORDER BY troop_id
            """,
            (match_id, target[0], target[1], a_slot),
        )
        defenders = [str(r["troop_id"]) for r in cur.fetchall()]

    entrenched = _entrenched_for_defender(conn, match_id, target, b_slot, turn)
    def_cmp = {i: min(v + (1 if entrenched else 0), 6) for i, v in enumerate(dice_b)}

    repelled = forfeit_a or not pairs_a
    attacker_losses = 0
    defender_losses = 0
    if not repelled:
        for ai, bi in pairs_a:
            if ai < 0 or ai >= len(dice_a):
                continue
            dv = def_cmp.get(bi)
            if dv is None:
                continue
            if dice_a[ai] > dv:
                defender_losses += 1
            else:
                attacker_losses += 1  # tie is won by the defender

    defender_losses = min(defender_losses, len(defenders))
    attacker_losses = min(attacker_losses, len(atk_troops))
    success = (not repelled) and (len(defenders) - defender_losses == 0)

    with conn.cursor() as cur:
        for tid in defenders[:defender_losses]:
            cur.execute(
                "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                (match_id, tid),
            )
        for idx, t in enumerate(atk_troops):
            tid = str(t["troop_id"])
            if idx < attacker_losses:
                cur.execute(
                    "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                    (match_id, tid),
                )
                affected.add((int(t["origin_q"]), int(t["origin_r"])))
            elif success:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (target[0], target[1], match_id, tid),
                )
            else:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (int(t["origin_q"]), int(t["origin_r"]), match_id, tid),
                )
                affected.add((int(t["origin_q"]), int(t["origin_r"])))
        if attack_id is not None:
            cur.execute(
                "UPDATE attacks SET status=%s WHERE match_id=%s AND attack_id=%s",
                ("repelled" if repelled else "resolved", match_id, attack_id),
            )
    affected.add(target)
    return {
        "success": success,
        "attacker_losses": attacker_losses,
        "defender_losses": defender_losses,
        "entrenched": entrenched,
        "occupied": bool(success),
    }


def _resolve_contested_pair_step(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    contest_id: str,
    step: dict[str, Any],
    dice_a: list[int],
    dice_b: list[int],
    pairs_a: list[tuple[int, int]],
    pairs_b: list[tuple[int, int]],
    forfeit_a: bool,
    forfeit_b: bool,
) -> dict[str, Any]:
    a_slot = int(step["side_a_slot"])
    b_slot = int(step["side_b_slot"])
    troops_a = _committed_troops_for_slot(conn, match_id, contest_id, a_slot)
    troops_b = _committed_troops_for_slot(conn, match_id, contest_id, b_slot)

    losses_a = 0
    losses_b = 0
    if forfeit_a or forfeit_b:
        # forfeited pairing: the forfeiting side loses every compared pair —
        # maximal losses among its still-committed troops (min of both counts)
        pair_loss = min(len(troops_a), len(troops_b))
        losses_a = pair_loss if forfeit_a else 0
        losses_b = pair_loss if forfeit_b else 0
    else:
        # each side's assignment determines which opposing dice its dice attack;
        # higher die wins each comparison, ties produce no loss (symmetric)
        for ai, bi in pairs_a:
            if ai < len(dice_a) and bi < len(dice_b) and dice_a[ai] > dice_b[bi]:
                losses_b += 1
        for bi, ai in pairs_b:
            if bi < len(dice_b) and ai < len(dice_a) and dice_b[bi] > dice_a[ai]:
                losses_a += 1
        losses_a = min(losses_a, len(troops_a))
        losses_b = min(losses_b, len(troops_b))

    with conn.cursor() as cur:
        for idx, t in enumerate(troops_a):
            tid = str(t["troop_id"])
            if idx < losses_a:
                cur.execute(
                    "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                    (match_id, tid),
                )
        for idx, t in enumerate(troops_b):
            tid = str(t["troop_id"])
            if idx < losses_b:
                cur.execute(
                    "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                    (match_id, tid),
                )
    return {
        "losses_a": losses_a,
        "losses_b": losses_b,
        "forfeit_a": forfeit_a,
        "forfeit_b": forfeit_b,
    }


def _finalize_contest(
    conn: psycopg.Connection, *, match_id: UUID, turn: int, contest: dict[str, Any]
) -> None:
    contest_id = str(contest["contest_id"])
    kind = str(contest["kind"])
    target = (int(contest["target_q"]), int(contest["target_r"]))
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, attacker_slot FROM attacks
            WHERE match_id=%s AND contest_id=%s
            ORDER BY attacker_slot, attack_id
            """,
            (match_id, contest_id),
        )
        atk_rows = [dict(r) for r in cur.fetchall()]

    winner: int | None = None
    if kind == "occupied":
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT slot FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND alive=TRUE
                GROUP BY slot
                """,
                (match_id, target[0], target[1]),
            )
            slots_now = [int(r[0]) for r in cur.fetchall()]
        winner = slots_now[0] if len(slots_now) == 1 else None
    else:
        survivor_slots: list[int] = []
        for row in atk_rows:
            s = int(row["attacker_slot"])
            if _committed_troops_for_slot(conn, match_id, contest_id, s):
                survivor_slots.append(s)
        if len(survivor_slots) == 1:
            winner = survivor_slots[0]
            for t in _committed_troops_for_slot(conn, match_id, contest_id, winner):
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                        (target[0], target[1], match_id, str(t["troop_id"])),
                    )
        # no sole survivor: all surviving committed troops remain at their origins

    for row in atk_rows:
        status = "resolved" if winner == int(row["attacker_slot"]) else "repelled"
        if status == "repelled":
            metrics.REPELS_TOTAL.labels(match_id=str(match_id)).inc()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE attacks SET status=%s WHERE match_id=%s AND attack_id=%s",
                (status, match_id, str(row["attack_id"])),
            )
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE combat_contests SET status='resolved', winner_slot=%s
            WHERE match_id=%s AND contest_id=%s
            """,
            (winner, match_id, contest_id),
        )


# ---------------------------------------------------------------------------
# Window close: timeout/forfeit for pending steps
# ---------------------------------------------------------------------------


def resolve_pending_contests_for_turn(
    conn: psycopg.Connection, *, match_id: UUID, turn: int, turn_seed: int | None = None
) -> dict[str, Any]:
    """Resolve every active contest's pending steps with timeout/forfeit rules."""
    results: list[dict[str, Any]] = []
    affected: set[tuple[int, int]] = set()
    # Hexes whose occupants combat may have changed this turn: every contest
    # target plus every committed troop's origin. Steps that resolved mid-window
    # (via assignment submission) never pass through the window-close loop below,
    # so resolve-time reconciliation needs this full coverage (reconcile is
    # idempotent for hexes whose ownership did not change).
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT target_q, target_r FROM combat_contests
            WHERE match_id=%s AND turn_number=%s
            """,
            (match_id, turn),
        )
        for r in cur.fetchall():
            affected.add((int(r[0]), int(r[1])))
        cur.execute(
            """
            SELECT DISTINCT at.origin_q, at.origin_r
            FROM attack_troops at
            JOIN attacks a ON a.match_id=at.match_id AND a.attack_id=at.attack_id
            JOIN combat_contests c
              ON c.match_id=a.match_id AND c.contest_id=a.contest_id
            WHERE c.match_id=%s AND c.turn_number=%s
            """,
            (match_id, turn),
        )
        for r in cur.fetchall():
            affected.add((int(r[0]), int(r[1])))
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT * FROM combat_contests
            WHERE match_id=%s AND turn_number=%s AND status='active'
            ORDER BY contest_id
            """,
            (match_id, turn),
        )
        contests = [dict(r) for r in cur.fetchall()]
    for contest in contests:
        while str(contest["status"]) == "active":
            step = _ensure_pending_step(
                conn, match_id=match_id, turn=turn, contest=contest, turn_seed=turn_seed
            )
            if step is None:
                break
            pairs_a = (
                [tuple(p) for p in (step["pairs_a"] or [])] or None
            )
            pairs_b = (
                [tuple(p) for p in (step["pairs_b"] or [])] or None
            )
            requires_b = bool(step["requires_b_assignment"])
            forfeit_a = not pairs_a
            forfeit_b = requires_b and not pairs_b
            res = _resolve_step(
                conn,
                match_id=match_id,
                turn=turn,
                contest=contest,
                step=step,
                pairs_a=pairs_a,
                pairs_b=pairs_b,
                forfeit_a=forfeit_a,
                forfeit_b=forfeit_b,
            )
            affected.update({(int(q), int(r)) for q, r in res.pop("affected")})
            results.append(res)
            contest = _get_contest(conn, match_id, str(contest["contest_id"]))
    return {"results": results, "affected_hexes": [list(h) for h in sorted(affected)]}


# ---------------------------------------------------------------------------
# Attack queries and assignment API (step-aware)
# ---------------------------------------------------------------------------


def _get_attack(conn: psycopg.Connection, match_id: UUID, attack_id: str) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT * FROM attacks WHERE match_id=%s AND attack_id=%s",
            (match_id, attack_id),
        )
        row = cur.fetchone()
    if not row:
        raise ServiceError(404, "not_found", "Attack not found")
    return dict(row)


def list_attacks_for_slot(
    conn: psycopg.Connection, match_id: UUID, turn: int, slot: int
) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, attacker_slot, target_q, target_r, kind, status, contest_id
            FROM attacks
            WHERE match_id=%s AND turn_number=%s AND attacker_slot=%s
            ORDER BY attack_id
            """,
            (match_id, turn, slot),
        )
        rows = [dict(r) for r in cur.fetchall()]
    attacks: list[dict[str, Any]] = []
    for r in rows:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT troop_id FROM attack_troops
                WHERE match_id=%s AND attack_id=%s AND slot=%s
                ORDER BY troop_id
                """,
                (match_id, r["attack_id"], slot),
            )
            tids = [str(x[0]) for x in cur.fetchall()]
        step_index: int | None = None
        step_status: str | None = None
        contest_id = r.get("contest_id")
        if contest_id:
            contest = _get_contest(conn, match_id, str(contest_id))
            if str(contest["status"]) == "active":
                step = _ensure_pending_step(
                    conn,
                    match_id=match_id,
                    turn=turn,
                    contest=contest,
                    turn_seed=_derived_turn_seed(conn, match_id),
                )
                if step is not None:
                    step_index = int(step["step_index"])
                    step_status = str(step["status"])
        attacks.append(
            {
                "attack_id": str(r["attack_id"]),
                "kind": str(r["kind"]),
                "attacker_player_id": f"p_{int(r['attacker_slot'])}",
                "target_hex": {"q": int(r["target_q"]), "r": int(r["target_r"])},
                "attacking_troop_ids": tids,
                "status": str(r["status"]),
                "contest_id": str(contest_id) if contest_id else None,
                "step_index": step_index,
                "step_status": step_status,
            }
        )
    return {"turn": turn, "attacks": attacks}


def get_dice_state(
    conn: psycopg.Connection, *, match_id: UUID, attack_id: str, slot: int
) -> dict[str, Any]:
    atk = _get_attack(conn, match_id, attack_id)
    contest_id = atk.get("contest_id")
    if not contest_id:
        raise ServiceError(409, "invalid_state", "Attack has no staged contest")
    contest = _get_contest(conn, match_id, str(contest_id))
    if str(contest["status"]) != "active":
        raise ServiceError(409, "invalid_state", "Contest already resolved")
    turn = int(contest["turn_number"])
    step = _ensure_pending_step(
        conn,
        match_id=match_id,
        turn=turn,
        contest=contest,
        turn_seed=_derived_turn_seed(conn, match_id),
    )
    if step is None:
        raise ServiceError(409, "invalid_state", "No pending combat step")
    side_a = int(step["side_a_slot"])
    side_b = int(step["side_b_slot"]) if step["side_b_slot"] is not None else None
    requires_b = bool(step["requires_b_assignment"])
    dice_a = [int(v) for v in (step["dice_a"] or [])]
    dice_b = [int(v) for v in (step["dice_b"] or [])]
    if slot == side_a:
        own, opp = dice_a, dice_b
    elif requires_b and side_b is not None and slot == side_b:
        own, opp = dice_b, dice_a
    else:
        raise ServiceError(403, "forbidden", "Not authorized for this attack")
    return {
        "attack_id": attack_id,
        "contest_id": str(contest_id),
        "step_index": int(step["step_index"]),
        "attacker_dice": [{"index": i, "value": v} for i, v in enumerate(own)],
        "defender_dice": [{"index": i, "value": v} for i, v in enumerate(opp)],
    }


def submit_assignment(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    attack_id: str,
    slot: int,
    pairs: list[dict[str, Any]],
) -> dict[str, Any]:
    with conn.transaction():
        atk = _get_attack(conn, match_id, attack_id)
        contest_id = atk.get("contest_id")
        if not contest_id:
            raise ServiceError(409, "invalid_state", "Attack has no staged contest")
        contest = _get_contest(conn, match_id, str(contest_id))
        if str(contest["status"]) != "active":
            raise ServiceError(409, "invalid_state", "Contest already resolved")
        turn = int(contest["turn_number"])
        step = _ensure_pending_step(
            conn,
            match_id=match_id,
            turn=turn,
            contest=contest,
            turn_seed=_derived_turn_seed(conn, match_id),
        )
        if step is None:
            raise ServiceError(409, "invalid_state", "No pending combat step")
        side_a = int(step["side_a_slot"])
        side_b = int(step["side_b_slot"]) if step["side_b_slot"] is not None else None
        requires_b = bool(step["requires_b_assignment"])
        if slot == side_a:
            side = "a"
        elif requires_b and side_b is not None and slot == side_b:
            side = "b"
        else:
            raise ServiceError(403, "forbidden", "Not authorized for this step")

        # clients submit indices only; any die value is rejected
        for p in pairs:
            if not isinstance(p, dict) or any(
                k in p for k in ("value", "attacker_value", "defender_value")
            ):
                raise ServiceError(
                    400, "invalid_assignment", "Assignment must not contain die values"
                )
        own_dice = step["dice_a"] if side == "a" else step["dice_b"]
        opp_dice = step["dice_b"] if side == "a" else step["dice_a"]
        own_n = len(list(own_dice or []))
        opp_n = len(list(opp_dice or []))
        seen_own: set[int] = set()
        seen_opp: set[int] = set()
        norm: list[tuple[int, int]] = []
        for p in pairs:
            if "attacker_index" not in p or "defender_index" not in p:
                raise ServiceError(400, "invalid_assignment", "Missing index in pair")
            oi = int(p["attacker_index"])  # own die index
            xi = int(p["defender_index"])  # opposing die index
            if oi not in range(own_n) or xi not in range(opp_n):
                raise ServiceError(400, "invalid_assignment", "Unknown die index")
            if oi in seen_own or xi in seen_opp:
                raise ServiceError(
                    400, "invalid_assignment", "Assignment must be injective"
                )
            seen_own.add(oi)
            seen_opp.add(xi)
            norm.append((oi, xi))

        pairs_a = [tuple(p) for p in (step["pairs_a"] or [])]
        pairs_b = [tuple(p) for p in (step["pairs_b"] or [])]
        if side == "a":
            pairs_a = norm
        else:
            pairs_b = norm

        step_status: str
        if requires_b and not (pairs_a and pairs_b):
            with conn.cursor() as cur:
                col = "pairs_a" if side == "a" else "pairs_b"
                cur.execute(
                    f"UPDATE combat_steps SET {col}=%s::jsonb "
                    "WHERE match_id=%s AND contest_id=%s AND step_index=%s",
                    (
                        json.dumps([list(p) for p in norm]),
                        match_id,
                        str(contest_id),
                        int(step["step_index"]),
                    ),
                )
            step_status = "awaiting_assignment"
        else:
            res = _resolve_step(
                conn,
                match_id=match_id,
                turn=turn,
                contest=contest,
                step=step,
                pairs_a=pairs_a,
                pairs_b=pairs_b,
                forfeit_a=False,
                forfeit_b=False,
            )
            step_status = str(res["status"])

    return {"attack_id": attack_id, "status": "assigned", "step_status": step_status}


def pending_steps_for_turn(conn: psycopg.Connection, match_id: UUID, turn: int) -> bool:
    """True when any combat step of the turn still awaits a required assignment."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1
            FROM combat_steps s
            JOIN combat_contests c ON c.match_id = s.match_id AND c.contest_id = s.contest_id
            WHERE s.match_id = %s AND c.turn_number = %s
              AND s.status = 'awaiting_assignment'
            LIMIT 1
            """,
            (match_id, turn),
        )
        return cur.fetchone() is not None


def _entrenched_for_defender(
    conn: psycopg.Connection,
    match_id: UUID,
    target: tuple[int, int],
    defender_slot: int | None,
    turn: int,
) -> bool:
    if defender_slot is None:
        return False
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT control_start_turn FROM entrenchment_tenure
            WHERE match_id=%s AND q=%s AND r=%s AND controlling_slot=%s
            """,
            (match_id, target[0], target[1], defender_slot),
        )
        row = cur.fetchone()
    if not row:
        return False
    start = int(row[0])
    return (turn - start) >= 4
