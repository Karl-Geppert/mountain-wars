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


def resolve_attack_simple(
    conn: psycopg.Connection, *, match_id: UUID, attack_id: str, turn: int
) -> dict[str, object]:
    """Resolve an occupied-hex attack (M5 subset).

    - Uses submitted pairs if present; otherwise unassigned -> repelled (timeout).
    - Applies defense entrenchment bonus (+1 capped at 6) when applicable.
    - On success: defenders in target eliminated, surviving attackers occupy target.
    - On failure/repel: surviving attackers return to origin.
    """
    atk = _get_attack(conn, match_id, attack_id)
    if atk["status"] in ("resolved", "repelled"):
        return {"attack_id": attack_id, "status": atk["status"], "skipped": True}
    target = (int(atk["target_q"]), int(atk["target_r"]))
    attacker_slot = int(atk["attacker_slot"])
    defender_slot = atk.get("defender_slot")
    defender_slot_i = int(defender_slot) if defender_slot is not None else None

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT side, die_index, value FROM attack_dice WHERE match_id=%s AND attack_id=%s",
            (match_id, attack_id),
        )
        dice = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT attacker_index, defender_index FROM attack_pairs
            WHERE match_id=%s AND attack_id=%s
            """,
            (match_id, attack_id),
        )
        pairs = [(int(r["attacker_index"]), int(r["defender_index"])) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT troop_id, slot, origin_q, origin_r FROM attack_troops
            WHERE match_id=%s AND attack_id=%s
            """,
            (match_id, attack_id),
        )
        atk_troops = [dict(r) for r in cur.fetchall()]

    atk_vals = {int(d["die_index"]): int(d["value"]) for d in dice if d["side"] == "attacker"}
    def_vals = {int(d["die_index"]): int(d["value"]) for d in dice if d["side"] == "defender"}
    entrenched = _entrenched_for_defender(conn, match_id, target, defender_slot_i, turn)
    def_cmp = {i: min(v + (1 if entrenched else 0), 6) for i, v in def_vals.items()}

    attacker_tids = [t["troop_id"] for t in atk_troops if int(t["slot"]) == attacker_slot]
    attacker_losses = 0
    defender_losses = 0

    repelled = len(pairs) == 0
    if not repelled:
        for ai, di in pairs:
            av = atk_vals.get(ai)
            dv = def_cmp.get(di)
            if av is None or dv is None:
                continue
            if av > dv:
                defender_losses += 1
            else:
                attacker_losses += 1

    defender_tids: list[str] = []
    if defender_slot_i is not None:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT troop_id FROM troops
                WHERE match_id=%s AND q=%s AND r=%s AND slot=%s AND alive=TRUE
                """,
                (match_id, target[0], target[1], defender_slot_i),
            )
            defender_tids = [r[0] for r in cur.fetchall()]

    success = (not repelled) and (len(defender_tids) > 0) and (
        max(len(defender_tids) - defender_losses, 0) == 0
    )
    if len(defender_tids) == 0:
        success = False

    with conn.cursor() as cur:
        for tid in defender_tids[: min(defender_losses, len(defender_tids))]:
            cur.execute(
                "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                (match_id, tid),
            )
        lost_attackers = set(attacker_tids[: min(attacker_losses, len(attacker_tids))])
        for tid in attacker_tids:
            if tid in lost_attackers:
                cur.execute(
                    "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                    (match_id, tid),
                )
                continue
            if success:
                cur.execute(
                    "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                    (target[0], target[1], match_id, tid),
                )
            else:
                origin = next((t for t in atk_troops if t["troop_id"] == tid), None)
                if origin:
                    cur.execute(
                        "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                        (int(origin["origin_q"]), int(origin["origin_r"]), match_id, tid),
                    )
        cur.execute(
            "UPDATE attacks SET status=%s WHERE match_id=%s AND attack_id=%s",
            ("repelled" if repelled else "resolved", match_id, attack_id),
        )

    return {
        "attack_id": attack_id,
        "status": "repelled" if repelled else "resolved",
        "success": success,
        "attacker_losses": min(attacker_losses, len(attacker_tids)),
        "defender_losses": min(defender_losses, len(defender_tids)),
        "entrenched": entrenched,
    }


def _resolve_contested_group(
    conn: psycopg.Connection,
    *,
    match_id: UUID,
    turn: int,
    target: tuple[int, int],
    attack_ids: list[str],
) -> list[dict[str, object]]:
    """Resolve contested-entry attacks on one hex as pairwise sequential (5.7 subset).

    Uses committed troops from attack_troops in deterministic slot order of participants.
    Per-pair dice are rolled deterministically; if no assignment pairs are available for a
    participant's attack record, that side cannot resolve pair comparisons in this subset
    (conservative: no losses from unassigned pairings). Cumulative losses applied immediately.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, attacker_slot
            FROM attacks
            WHERE match_id=%s AND attack_id = ANY(%s)
            ORDER BY attacker_slot, attack_id
            """,
            (match_id, attack_ids),
        )
        atk_rows = [dict(r) for r in cur.fetchall()]
    if not atk_rows:
        return []

    participants: list[int] = []
    by_slot: dict[int, dict[str, Any]] = {}
    for r in atk_rows:
        slot = int(r["attacker_slot"])
        if slot not in by_slot:
            participants.append(slot)
            by_slot[slot] = {"attack_ids": [], "troops": []}
        by_slot[slot]["attack_ids"].append(str(r["attack_id"]))
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT troop_id, origin_q, origin_r
                FROM attack_troops
                WHERE match_id=%s AND attack_id=%s AND slot=%s
                ORDER BY troop_id
                """,
                (match_id, r["attack_id"], slot),
            )
            troops = [dict(x) for x in cur.fetchall()]
        by_slot[slot]["troops"].extend(troops)

    # dedupe troop records per slot preserving order
    for slot in participants:
        seen: set[str] = set()
        uniq = []
        for t in by_slot[slot]["troops"]:
            if t["troop_id"] in seen:
                continue
            seen.add(str(t["troop_id"]))
            uniq.append(t)
        by_slot[slot]["troops"] = uniq

    committed: dict[int, list[dict[str, Any]]] = {
        slot: list(by_slot[slot]["troops"]) for slot in participants
    }
    # track if a slot has any submitted assignment across its contested attack records
    has_assignment: dict[int, bool] = {}
    for slot in participants:
        assigned = False
        for aid in by_slot[slot]["attack_ids"]:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM attack_pairs WHERE match_id=%s AND attack_id=%s LIMIT 1",
                    (match_id, aid),
                )
                if cur.fetchone() is not None:
                    assigned = True
                    break
        has_assignment[slot] = assigned

    # pairwise sequential: (s1,s2),(s1,s3),(s2,s3),...
    for i, sa in enumerate(participants):
        for sb in participants[i + 1 :]:
            troops_a = committed.get(sa, [])
            troops_b = committed.get(sb, [])
            if not troops_a or not troops_b:
                continue
            # per-pair dice based on currently committed troops
            pair_key = (
                f"contest:{target[0]}:{target[1]}:{sa}:{sb}:"
                f"{len(troops_a)}:{len(troops_b)}"
            )
            seed = _derived_turn_seed(conn, match_id)
            dice_a = roll_dice(seed, match_id, turn, pair_key, f"slot_{sa}", len(troops_a))
            dice_b = roll_dice(seed, match_id, turn, pair_key, f"slot_{sb}", len(troops_b))
            # without per-pair assignment API, resolve comparisons only when both sides have
            # some submitted assignment intent on their attack records; otherwise no losses.
            if not (has_assignment.get(sa) and has_assignment.get(sb)):
                continue
            # deterministic index pairing by sorted indices (interim; spec prefers attacker-chosen)
            pairs = list(zip(range(len(dice_a)), range(len(dice_b)), strict=False))
            losses_a = 0
            losses_b = 0
            for ia, ib in pairs:
                va = dice_a[ia]
                vb = dice_b[ib]
                # contested entry: treat as opposed rolls; ties -> both? spec states pair resolution
                # "higher number wins... ties SHALL be won by the defender" in general combat, but
                # contested pairwise is symmetric contest - use no defender bonus and break ties as
                # mutual no-elimination in this subset except higher wins.
                if va > vb:
                    losses_b += 1
                elif vb > va:
                    losses_a += 1
                else:
                    # tie: no elimination in symmetric contested subset
                    pass
            if losses_a:
                committed[sa] = troops_a[losses_a:]
            if losses_b:
                committed[sb] = troops_b[losses_b:]

    survivors = [s for s in participants if committed.get(s)]
    winner: int | None = survivors[0] if len(survivors) == 1 else None

    results: list[dict[str, object]] = []
    # apply outcomes: winner occupies target, others return to origin (surviving committed troops)
    for slot in participants:
        slot_attack_ids = by_slot[slot]["attack_ids"]
        surviving = {t["troop_id"] for t in committed.get(slot, [])}
        all_troops = by_slot[slot]["troops"]
        with conn.cursor() as cur:
            for t in all_troops:
                tid = str(t["troop_id"])
                if tid in surviving and winner == slot:
                    cur.execute(
                        "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                        (target[0], target[1], match_id, tid),
                    )
                elif tid in surviving:
                    cur.execute(
                        "UPDATE troops SET q=%s, r=%s WHERE match_id=%s AND troop_id=%s",
                        (int(t["origin_q"]), int(t["origin_r"]), match_id, tid),
                    )
                else:
                    cur.execute(
                        "UPDATE troops SET alive=FALSE WHERE match_id=%s AND troop_id=%s",
                        (match_id, tid),
                    )
            for aid in slot_attack_ids:
                status = "resolved"
                if winner is None or winner != slot:
                    # repelled/returned if not sole winner occupying
                    status = "repelled" if not surviving or winner != slot else "resolved"
                cur.execute(
                    "UPDATE attacks SET status=%s WHERE match_id=%s AND attack_id=%s",
                    (status, match_id, aid),
                )
        results.append(
            {
                "attack_id": slot_attack_ids[0] if slot_attack_ids else None,
                "status": "resolved" if winner == slot else "repelled",
                "success": winner == slot,
                "contested": True,
                "slot": slot,
            }
        )
    return results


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


def resolve_pending_attacks_for_turn(
    conn: psycopg.Connection, *, match_id: UUID, turn: int
) -> list[dict[str, object]]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id, kind, target_q, target_r
            FROM attacks
            WHERE match_id=%s AND turn_number=%s AND status IN ('awaiting_assignment','assigned')
            ORDER BY target_q, target_r, attacker_slot, attack_id
            """,
            (match_id, turn),
        )
        rows = [dict(r) for r in cur.fetchall()]
    results: list[dict[str, object]] = []
    # group contested attacks by target for pairwise resolution
    grouped: dict[tuple[int, int], list[str]] = {}
    non_grouped: list[str] = []
    for r in rows:
        aid = str(r["attack_id"])
        if str(r.get("kind")) == "contested":
            key = (int(r["target_q"]), int(r["target_r"]))
            grouped.setdefault(key, []).append(aid)
        else:
            non_grouped.append(aid)
    # resolve contested groups first per target in deterministic order
    for target in sorted(grouped.keys()):
        results.extend(
            _resolve_contested_group(
                conn, match_id=match_id, turn=turn, target=target, attack_ids=grouped[target]
            )
        )
    # resolve remaining attacks in existing deterministic order (re-fetch order for safety)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT attack_id FROM attacks
            WHERE match_id=%s AND turn_number=%s AND status IN ('awaiting_assignment','assigned')
              AND kind <> 'contested'
            ORDER BY target_q, target_r, attacker_slot, attack_id
            """,
            (match_id, turn),
        )
        ids = [str(r["attack_id"]) for r in cur.fetchall()]
    for aid in ids:
        results.append(resolve_attack_simple(conn, match_id=match_id, attack_id=aid, turn=turn))
    return results
