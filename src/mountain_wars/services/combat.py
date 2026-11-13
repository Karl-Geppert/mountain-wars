"""Combat services (M5 scaffolding)."""

from __future__ import annotations

import hashlib
import random
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from mountain_wars.services.matches import ServiceError


def _derived_rng(seed: int | None, *parts: Any) -> random.Random:
    base = str(seed if seed is not None else 0)
    text = "|".join([base] + [str(p) for p in parts])
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big", signed=False))


def roll_dice(
    seed: int | None, match_id: UUID, turn: int, attack_id: str, side: str, count: int
) -> list[int]:
    rng = _derived_rng(seed, match_id, turn, attack_id, side, count)
    return [rng.randint(1, 6) for _ in range(count)]


def create_attack_with_dice(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    attack_id: str,
    attacker_slot: int,
    defender_slot: int | None,
    target: tuple[int, int],
    kind: str,
    attacker_troop_ids: list[str],
    attacker_origins: dict[str, tuple[int, int]],
    defender_count: int,
    turn_seed: int | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO attacks (
                match_id, turn_number, attack_id, attacker_slot, defender_slot,
                target_q, target_r, kind, status
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'awaiting_assignment')
            """,
            (
                match_id,
                turn,
                attack_id,
                attacker_slot,
                defender_slot,
                target[0],
                target[1],
                kind,
            ),
        )
        for tid in attacker_troop_ids:
            oq, orr = attacker_origins.get(tid, target)
            cur.execute(
                """
                INSERT INTO attack_troops (match_id, attack_id, troop_id, slot, origin_q, origin_r)
                VALUES (%s,%s,%s,%s,%s,%s)
                """,
                (match_id, attack_id, tid, attacker_slot, oq, orr),
            )
    atk_dice = roll_dice(
        turn_seed, match_id, turn, attack_id, "attacker", len(attacker_troop_ids)
    )
    def_dice = roll_dice(turn_seed, match_id, turn, attack_id, "defender", defender_count)
    with conn.cursor() as cur:
        for i, v in enumerate(atk_dice):
            cur.execute(
                """
                INSERT INTO attack_dice (match_id, attack_id, side, die_index, value)
                VALUES (%s,%s,'attacker',%s,%s)
                """,
                (match_id, attack_id, i, v),
            )
        for i, v in enumerate(def_dice):
            cur.execute(
                """
                INSERT INTO attack_dice (match_id, attack_id, side, die_index, value)
                VALUES (%s,%s,'defender',%s,%s)
                """,
                (match_id, attack_id, i, v),
            )


def list_attacks_for_slot(
    conn: psycopg.Connection, match_id: UUID, turn: int, slot: int
) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, attacker_slot, target_q, target_r, status
            FROM attacks
            WHERE match_id=%s AND turn_number=%s AND attacker_slot=%s
            ORDER BY attack_id
            """,
            (match_id, turn, slot),
        )
        rows = cur.fetchall()
    attacks = []
    for r in rows:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT troop_id FROM attack_troops
                WHERE match_id=%s AND attack_id=%s AND slot=%s
                """,
                (match_id, r["attack_id"], slot),
            )
            tids = [x[0] for x in cur.fetchall()]
        attacks.append(
            {
                "attack_id": r["attack_id"],
                "attacker_player_id": f"p_{int(r['attacker_slot'])}",
                "target_hex": {"q": int(r["target_q"]), "r": int(r["target_r"])},
                "attacking_troop_ids": tids,
                "status": r["status"],
            }
        )
    return {"turn": turn, "attacks": attacks}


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


def get_dice_state(
    conn: psycopg.Connection, *, match_id: UUID, attack_id: str, slot: int
) -> dict[str, Any]:
    atk = _get_attack(conn, match_id, attack_id)
    if int(atk["attacker_slot"]) != slot:
        raise ServiceError(403, "forbidden", "Not authorized for this attack")
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT side, die_index, value FROM attack_dice
            WHERE match_id=%s AND attack_id=%s
            ORDER BY side, die_index
            """,
            (match_id, attack_id),
        )
        rows = cur.fetchall()
    attacker_dice = [
        {"index": int(r["die_index"]), "value": int(r["value"])}
        for r in rows
        if r["side"] == "attacker"
    ]
    defender_dice = [
        {"index": int(r["die_index"]), "value": int(r["value"])}
        for r in rows
        if r["side"] == "defender"
    ]
    return {
        "attack_id": attack_id,
        "attacker_dice": attacker_dice,
        "defender_dice": defender_dice,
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
        if int(atk["attacker_slot"]) != slot:
            raise ServiceError(403, "forbidden", "Not authorized for this attack")
        if atk["status"] not in ("awaiting_assignment", "assigned"):
            raise ServiceError(409, "invalid_state", "Attack not assignable")
        # reject if client tries to send die values
        for p in pairs:
            if "value" in p or "attacker_value" in p or "defender_value" in p:
                raise ServiceError(
                    400, "invalid_assignment", "Assignment must not contain die values"
                )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT side, die_index FROM attack_dice WHERE match_id=%s AND attack_id=%s",
                (match_id, attack_id),
            )
            dice_rows = cur.fetchall()
        atk_idx = {int(i) for (s, i) in dice_rows if s == "attacker"}
        def_idx = {int(i) for (s, i) in dice_rows if s == "defender"}
        seen_a: set[int] = set()
        seen_d: set[int] = set()
        norm_pairs: list[tuple[int, int]] = []
        for p in pairs:
            if "attacker_index" not in p or "defender_index" not in p:
                raise ServiceError(400, "invalid_assignment", "Missing index in pair")
            ai = int(p["attacker_index"])
            di = int(p["defender_index"])
            if ai not in atk_idx or di not in def_idx:
                raise ServiceError(400, "invalid_assignment", "Unknown die index")
            if ai in seen_a or di in seen_d:
                raise ServiceError(
                    400, "invalid_assignment", "Assignment must be injective"
                )
            seen_a.add(ai)
            seen_d.add(di)
            norm_pairs.append((ai, di))
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM attack_pairs WHERE match_id=%s AND attack_id=%s",
                (match_id, attack_id),
            )
            for ai, di in norm_pairs:
                cur.execute(
                    """
                    INSERT INTO attack_pairs (match_id, attack_id, attacker_index, defender_index)
                    VALUES (%s,%s,%s,%s)
                    """,
                    (match_id, attack_id, ai, di),
                )
            cur.execute(
                "UPDATE attacks SET status='assigned' WHERE match_id=%s AND attack_id=%s",
                (match_id, attack_id),
            )
    return {"attack_id": attack_id, "status": "assigned"}
