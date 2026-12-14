"""Match and bot services (M3 walking skeleton)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from mountain_wars.db.persistence import bulk_load_world_definition, initialize_match_state
from mountain_wars.logging import get_logger
from mountain_wars.services.ids import (
    new_bot_id,
    new_bot_secret,
    new_match_id,
    new_match_token,
    new_spectator_token,
    player_id_for_slot,
)
from mountain_wars.world.coords import AxialCoord, hex_distance, in_bounds, in_bounds_neighbors
from mountain_wars.world.definition import loads_definition
from mountain_wars.world.generator import generate_world
from mountain_wars.world.model import WorldDefinition


class ServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass
class AuthContext:
    match_id: UUID
    bot_id: str
    player_id: str
    slot: int
    role: str
    match_token: str


def _utcnow() -> datetime:
    return datetime.now(UTC)


def register_bot(conn: psycopg.Connection, name: str | None = None) -> dict[str, Any]:
    bot_id = new_bot_id()
    secret = new_bot_secret()
    with conn.transaction():
        conn.execute(
            "INSERT INTO bots (bot_id, secret, name) VALUES (%s, %s, %s)",
            (bot_id, secret, name),
        )
    return {"bot_id": bot_id, "secret": secret}


def authenticate_bot(conn: psycopg.Connection, bot_id: str, secret: str) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT bot_id, secret FROM bots WHERE bot_id = %s", (bot_id,))
        row = cur.fetchone()
    if not row or row["secret"] != secret:
        raise ServiceError(401, "unauthorized", "Invalid bot credentials")
    return dict(row)


def _resolve_world_definition(world_spec: dict[str, Any], player_count: int) -> WorldDefinition:
    if "definition" in world_spec and world_spec["definition"] is not None:
        definition = world_spec["definition"]
        if isinstance(definition, str):
            world = loads_definition(definition)
        else:
            world = WorldDefinition.from_dict(definition)
        return world
    if "seed" in world_spec and "generator" in world_spec:
        gen = world_spec.get("generator") or {}
        raw_radius = gen.get("size", gen.get("radius"))
        if raw_radius is None:
            raise ServiceError(400, "bad_request", "generator.size (radius) is required")
        radius = int(raw_radius)
        water_ratio = float(gen.get("water_ratio", 0.25))
        seed = int(world_spec["seed"])
        return generate_world(
            seed=seed,
            radius=radius,
            player_count=player_count,
            water_ratio=water_ratio,
        )
    if "definition_ref" in world_spec:
        # Minimal: treat ref as inline-loadable path/content not implemented; require definition.
        raise ServiceError(400, "bad_request", "definition_ref not supported in M3")
    raise ServiceError(400, "bad_request", "Invalid world specification")


def _starting_troops_max(radius: int) -> int:
    total = 3 * radius * (radius + 1) + 1
    return max(3, min(total // 1000, 500))


def create_match(
    conn: psycopg.Connection,
    *,
    request: dict[str, Any],
    creator_bot_id: str,
    creator_secret: str,
) -> dict[str, Any]:
    authenticate_bot(conn, creator_bot_id, creator_secret)
    player_count = int(request.get("player_count", 0))
    if player_count < 2 or player_count > 4:
        raise ServiceError(400, "bad_request", "player_count must be between 2 and 4")
    mode = request.get("mode", "domination")
    if mode != "domination":
        raise ServiceError(400, "bad_request", "Only domination mode is supported in v1")
    turn_length = int(request.get("turn_length_seconds", 30))
    if turn_length < 1:
        raise ServiceError(400, "bad_request", "turn_length_seconds must be >= 1")
    world_spec = request.get("world") or {}
    # resolve definition for validation/bounds (and store for start)
    world = _resolve_world_definition(world_spec, player_count)
    if world.player_count != player_count:
        # ensure definition provides enough capitals for requested slots
        if len(world.capital_coords_by_slot()) < player_count:
            raise ServiceError(
                400,
                "bad_request",
                "world does not provide enough capitals for player_count",
            )
        world.player_count = player_count
    stp = request.get("starting_troops_per_player", 3)
    stp = int(stp)
    stp_max = _starting_troops_max(world.radius)
    if stp < 3 or stp > stp_max:
        raise ServiceError(400, "bad_request", "starting_troops_per_player out of allowed range")
    match_id = new_match_id()
    now = _utcnow()
    expires_at = now + timedelta(hours=24)
    creator_slot = 1
    creator_player_id = player_id_for_slot(creator_slot)
    creator_token = new_match_token()
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO matches (
                match_id, state, mode, player_count, turn_length_seconds,
                starting_troops_per_player, turn_number, created_at, lobby_expires_at,
                creator_slot, creator_bot_id, world_spec, world_definition, initial_seed
            ) VALUES (%s,'LOBBY',%s,%s,%s,%s,0,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)
            """,
            (
                match_id,
                mode,
                player_count,
                turn_length,
                stp,
                now,
                expires_at,
                creator_slot,
                creator_bot_id,
                json.dumps(world_spec),
                json.dumps(world.to_dict()),
                world.seed,
            ),
        )
        conn.execute(
            """
            INSERT INTO match_players (
                match_id, slot, bot_id, player_id, role, match_token, joined_at
            )
            VALUES (%s,%s,%s,%s,'creator',%s,%s)
            """,
            (match_id, creator_slot, creator_bot_id, creator_player_id, creator_token, now),
        )
    match = get_match(conn, match_id)
    match["credentials"] = {
        "match_token": creator_token,
        "player_id": creator_player_id,
        "slot": creator_slot,
    }
    return match


def _expire_lobbies(conn: psycopg.Connection) -> None:
    now = _utcnow()
    conn.execute(
        """
        UPDATE matches
        SET state = 'CANCELLED', result = 'cancelled', ended_at = %s, updated_at = %s
        WHERE state = 'LOBBY' AND lobby_expires_at IS NOT NULL AND lobby_expires_at <= %s
        """,
        (now, now, now),
    )


def get_match(conn: psycopg.Connection, match_id: UUID) -> dict[str, Any]:
    with conn.transaction():
        _expire_lobbies(conn)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM matches WHERE match_id = %s", (match_id,))
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match not found")
        cur.execute(
            """
            SELECT slot, bot_id, player_id, role
            FROM match_players WHERE match_id = %s ORDER BY slot
            """,
            (match_id,),
        )
        roster = [dict(r) for r in cur.fetchall()]
    available = int(m["player_count"]) - len(roster)
    return {
        "match_id": str(m["match_id"]),
        "state": m["state"],
        "mode": m.get("mode", "domination"),
        "turn_length_seconds": m["turn_length_seconds"],
        "starting_troops_per_player": m["starting_troops_per_player"],
        "player_count": m["player_count"],
        "effective_player_count": (
            len(roster) if m["state"] == "ACTIVE" or m.get("roster_frozen") else None
        ),
        "roster": roster,
        "available_slots": max(available, 0),
        "turn": m.get("turn_number", 0),
        "result": m.get("result") or ("in_progress" if m["state"] == "ACTIVE" else None),
        "end_reason": m.get("end_reason"),
        "winner_player_id": (
            player_id_for_slot(m["winner_slot"]) if m.get("winner_slot") else None
        ),
        "created_at": m["created_at"].isoformat() if m.get("created_at") else None,
        "expires_at": (
            m["lobby_expires_at"].isoformat() if m.get("lobby_expires_at") else None
        ),
    }


def list_matches(conn: psycopg.Connection, state: str | None = None) -> list[dict[str, Any]]:
    with conn.transaction():
        _expire_lobbies(conn)
    q = "SELECT match_id FROM matches"
    params: list[Any] = []
    if state:
        q += " WHERE state = %s"
        params.append(state)
    q += " ORDER BY created_at DESC"
    with conn.cursor() as cur:
        cur.execute(q, params)
        ids = [row[0] for row in cur.fetchall()]
    return [get_match(conn, mid) for mid in ids]


def join_match(
    conn: psycopg.Connection, match_id: UUID, bot_id: str, secret: str
) -> dict[str, Any]:
    authenticate_bot(conn, bot_id, secret)
    with conn.transaction():
        _expire_lobbies(conn)
        cur = conn.execute(
            "SELECT state, player_count FROM matches WHERE match_id = %s FOR UPDATE",
            (match_id,),
        )
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match not found")
        state, player_count = m[0], int(m[1])
        if state != "LOBBY":
            raise ServiceError(409, "match_not_joinable", "Match is not joinable")
        cur = conn.execute(
            "SELECT slot, bot_id FROM match_players WHERE match_id = %s ORDER BY slot FOR UPDATE",
            (match_id,),
        )
        existing = cur.fetchall()
        if any(r[1] == bot_id for r in existing):
            raise ServiceError(409, "match_not_joinable", "Bot already joined this match")
        taken = {int(r[0]) for r in existing}
        slot = None
        for s in range(1, player_count + 1):
            if s not in taken:
                slot = s
                break
        if slot is None:
            raise ServiceError(409, "match_not_joinable", "Match has no available slots")
        player_id = player_id_for_slot(slot)
        token = new_match_token()
        conn.execute(
            """
            INSERT INTO match_players (
                match_id, slot, bot_id, player_id, role, match_token, joined_at
            )
            VALUES (%s,%s,%s,%s,'player',%s,%s)
            """,
            (match_id, slot, bot_id, player_id, token, _utcnow()),
        )
    return {
        "match_id": str(match_id),
        "player_id": player_id,
        "slot": slot,
        "credentials": {"match_token": token, "player_id": player_id, "slot": slot},
    }


def authenticate_match_token(
    conn: psycopg.Connection, match_id: UUID, match_token: str
) -> AuthContext:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT match_id, slot, bot_id, player_id, role, match_token
            FROM match_players
            WHERE match_token = %s
            """,
            (match_token,),
        )
        row = cur.fetchone()
    if not row:
        raise ServiceError(401, "unauthorized", "Missing or invalid match credential")
    if UUID(str(row["match_id"])) != match_id:
        raise ServiceError(403, "cross_match_credential", "Credential is not valid for this match")
    return AuthContext(
        match_id=UUID(str(row["match_id"])),
        bot_id=str(row["bot_id"]),
        player_id=str(row["player_id"]),
        slot=int(row["slot"]),
        role=str(row["role"]),
        match_token=str(row["match_token"]),
    )


def start_match(conn: psycopg.Connection, match_id: UUID, auth: AuthContext) -> dict[str, Any]:
    if auth.role != "creator":
        raise ServiceError(403, "forbidden", "Only the creator can start the match")
    with conn.transaction():
        _expire_lobbies(conn)
        cur = conn.execute(
            """
            SELECT state, player_count, starting_troops_per_player, world_definition
            FROM matches
            WHERE match_id = %s
            FOR UPDATE
            """,
            (match_id,),
        )
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match not found")
        if m[0] != "LOBBY":
            raise ServiceError(409, "invalid_state", "Match is not in LOBBY")
        cur = conn.execute(
            "SELECT slot FROM match_players WHERE match_id = %s ORDER BY slot",
            (match_id,),
        )
        joined_slots = [int(r[0]) for r in cur.fetchall()]
        if len(joined_slots) < 2:
            raise ServiceError(
                409,
                "invalid_state",
                "At least 2 joined players are required to start",
            )
        world_def = m[3]
        if world_def is None:
            raise ServiceError(500, "bad_request", "Missing world definition")
        if isinstance(world_def, str):
            world = loads_definition(world_def)
        else:
            world = WorldDefinition.from_dict(world_def)
        # bulk load terrain if not already present
        cur = conn.execute(
            "SELECT 1 FROM match_hex_terrain WHERE match_id = %s LIMIT 1",
            (match_id,),
        )
        if cur.fetchone() is None:
            bulk_load_world_definition(conn, match_id, world)
        initialize_match_state(
            conn,
            match_id=match_id,
            world=world,
            joined_slots=joined_slots,
            starting_troops_per_player=int(m[2]),
            state="ACTIVE",
            turn_number=1,
        )
        now = _utcnow()
        # minimal: set turn deadline = now + turn_length (turn engine minimal 4.1)
        cur = conn.execute(
            "SELECT turn_length_seconds FROM matches WHERE match_id = %s",
            (match_id,),
        )
        row = cur.fetchone()
        tlen = int(row[0]) if row else 30
        deadline = now + timedelta(seconds=tlen)
        # deterministic per-turn seed derived from initial seed and turn number
        initial_seed = int(world.seed)
        current_turn_seed = (initial_seed * 1_000_003 + 1) & 0x7FFFFFFFFFFFFFFF
        conn.execute(
            """
            UPDATE matches
            SET state='ACTIVE',
                roster_frozen=TRUE,
                started_at=%s,
                updated_at=%s,
                window_started_at=%s,
                window_ends_at=%s,
                current_turn_seed=%s,
                initial_seed=COALESCE(initial_seed, %s)
            WHERE match_id=%s
            """,
            (now, now, now, deadline, current_turn_seed, initial_seed, match_id),
        )
    match = get_match(conn, match_id)
    return {
        "match_id": str(match_id),
        "state": "ACTIVE",
        "turn": 1,
        "turn_deadline": deadline.isoformat(),
        "effective_player_count": len(joined_slots),
        "roster": match["roster"],
    }


def _match_deadline(conn: psycopg.Connection, match_id: UUID) -> str | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT started_at, turn_length_seconds, turn_number, state, window_ends_at
            FROM matches
            WHERE match_id = %s
            """,
            (match_id,),
        )
        m = cur.fetchone()
    if not m or m["state"] != "ACTIVE" or not m.get("started_at"):
        return None
    if m.get("window_ends_at"):
        return m["window_ends_at"].isoformat()
    base = m["started_at"]
    turn = int(m.get("turn_number") or 1)
    tlen = int(m.get("turn_length_seconds") or 30)
    dl = base + timedelta(seconds=tlen * turn)
    return dl.isoformat()


def get_state(conn: psycopg.Connection, match_id: UUID, auth: AuthContext) -> dict[str, Any]:
    # advance if deadline passed (M4 lifecycle)
    from mountain_wars.services import turns as turn_svc  # local import to avoid cycle

    turn_svc.maybe_auto_resolve(conn, match_id)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM matches WHERE match_id = %s", (match_id,))
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match not found")
        turn = int(m.get("turn_number") or 0)
        # own troops
        cur.execute(
            "SELECT troop_id, q, r FROM troops WHERE match_id = %s AND slot = %s AND alive = TRUE",
            (match_id, auth.slot),
        )
        troop_rows = cur.fetchall()
        own_troops = [
            {"troop_id": r["troop_id"], "hex": {"q": int(r["q"]), "r": int(r["r"])}}
            for r in troop_rows
        ]
        troop_hexes = {AxialCoord(int(r["q"]), int(r["r"])) for r in troop_rows}

        # look actions this turn (distance-2 scouting for remainder of turn)
        look_origins: set[AxialCoord] = set()
        if turn >= 1:
            cur.execute(
                """
                SELECT ta.troop_id
                FROM turn_actions ta
                WHERE ta.match_id=%s AND ta.turn_number=%s AND ta.slot=%s AND ta.action_type='look'
                """,
                (match_id, turn, auth.slot),
            )
            look_troop_ids = {r["troop_id"] for r in cur.fetchall()}
            for tr in troop_rows:
                if tr["troop_id"] in look_troop_ids:
                    look_origins.add(AxialCoord(int(tr["q"]), int(tr["r"])))

        cur.execute("SELECT radius FROM worlds WHERE match_id = %s", (match_id,))
        wrow = cur.fetchone()
        radius = int(wrow["radius"]) if wrow else 0

        # visibility: adjacency to own troops + distance-2 from look origins (current turn)
        visible: set[AxialCoord] = set()
        for h in troop_hexes:
            if in_bounds(h, radius):
                visible.add(h)
            for nb in in_bounds_neighbors(h, radius):
                visible.add(nb)
        if look_origins:
            # include hexes within distance 2 of scouting troop hex
            q_bounds = [c.q for c in look_origins]
            r_bounds = [c.r for c in look_origins]
            qmin, qmax = min(q_bounds) - 2, max(q_bounds) + 2
            rmin, rmax = min(r_bounds) - 2, max(r_bounds) + 2
            for q in range(qmin, qmax + 1):
                for r in range(rmin, rmax + 1):
                    c = AxialCoord(q, r)
                    if not in_bounds(c, radius):
                        continue
                    if any(hex_distance(c, o) <= 2 for o in look_origins):
                        visible.add(c)

        visible_hexes: list[dict[str, Any]] = []
        if visible:
            coords = list(visible)
            qvals = [c.q for c in coords]
            rvals = [c.r for c in coords]
            cur.execute(
                """
                WITH vis AS (
                  SELECT unnest(%s::int[]) AS q, unnest(%s::int[]) AS r
                )
                SELECT t.q, t.r, t.terrain, hs.owner_slot, dc.slot AS capital_player_slot
                FROM vis v
                JOIN match_hex_terrain t ON t.match_id=%s AND t.q=v.q AND t.r=v.r
                LEFT JOIN hex_state hs ON hs.match_id=t.match_id AND hs.q=t.q AND hs.r=t.r
                LEFT JOIN designated_capitals dc ON dc.match_id=t.match_id AND dc.q=t.q AND dc.r=t.r
                """,
                (qvals, rvals, match_id),
            )
            hex_rows = [dict(r) for r in cur.fetchall()]
            # occupants for visible hexes (enemy troop_ids not exposed in player state)
            cur.execute(
                """
                WITH vis AS (
                  SELECT unnest(%s::int[]) AS q, unnest(%s::int[]) AS r
                )
                SELECT tr.q, tr.r, tr.slot, tr.troop_id
                FROM vis v
                JOIN troops tr ON tr.match_id=%s AND tr.q=v.q AND tr.r=v.r AND tr.alive=TRUE
                """,
                (qvals, rvals, match_id),
            )
            occ_rows = cur.fetchall()
            occ_map: dict[tuple[int, int], dict[int, list[str]]] = {}
            for tr in occ_rows:
                key = (int(tr["q"]), int(tr["r"]))
                slot_map = occ_map.setdefault(key, {})
                slot_map.setdefault(int(tr["slot"]), []).append(tr["troop_id"])

            for row in hex_rows:
                key = (int(row["q"]), int(row["r"]))
                owner_slot = row.get("owner_slot")
                cap_slot = row.get("capital_player_slot")
                occupants = []
                for s, tids in sorted(occ_map.get(key, {}).items()):
                    occ_entry: dict[str, Any] = {
                        "player_id": player_id_for_slot(s),
                        "count": len(tids),
                    }
                    if s == auth.slot:
                        occ_entry["troop_ids"] = sorted(tids)
                    occupants.append(occ_entry)
                visible_hexes.append(
                    {
                        "hex": {"q": key[0], "r": key[1]},
                        "terrain": row["terrain"],
                        "owner_player_id": (
                            player_id_for_slot(int(owner_slot)) if owner_slot else None
                        ),
                        "capital_player_id": (
                            player_id_for_slot(int(cap_slot)) if cap_slot else None
                        ),
                        "occupants": occupants,
                    }
                )

    deadline = _match_deadline(conn, match_id)
    return {
        "match_id": str(match_id),
        "state": m["state"],
        "turn": turn,
        "turn_deadline": deadline,
        "player_id": player_id_for_slot(auth.slot),
        "last_turn_seed": m.get("last_turn_seed"),
        "troops": own_troops,
        "visible_hexes": visible_hexes,
    }


def _require_creator(auth: AuthContext) -> None:
    if auth.role != "creator":
        raise ServiceError(
            403, "not_creator", "Only the match creator may manage the spectator token"
        )


def get_or_mint_spectator_token(
    conn: psycopg.Connection, match_id: UUID, auth: AuthContext
) -> dict[str, Any]:
    _require_creator(auth)
    logger = get_logger("mountain_wars.spectator")
    with conn.transaction():
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT spectator_token FROM matches WHERE match_id=%s FOR UPDATE",
                (match_id,),
            )
            row = cur.fetchone()
        if not row:
            raise ServiceError(404, "not_found", "Match not found")
        token = row.get("spectator_token")
        minted = False
        if not token:
            token = new_spectator_token(str(match_id))
            minted = True
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE matches
                    SET spectator_token=%s, spectator_token_created_at=%s, updated_at=%s
                    WHERE match_id=%s
                    """,
                    (token, _utcnow(), _utcnow(), match_id),
                )
        logger.info(
            "spectator_token_access",
            extra={"match_id": str(match_id), "actor_slot": auth.slot, "minted": minted},
        )
    return {"match_id": str(match_id), "spectator_token": token}


def rotate_spectator_token(
    conn: psycopg.Connection, match_id: UUID, auth: AuthContext
) -> dict[str, Any]:
    _require_creator(auth)
    logger = get_logger("mountain_wars.spectator")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM matches WHERE match_id=%s FOR UPDATE", (match_id,))
            if cur.fetchone() is None:
                raise ServiceError(404, "not_found", "Match not found")
        token = new_spectator_token(str(match_id))
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE matches
                SET spectator_token=%s, spectator_token_created_at=%s, updated_at=%s
                WHERE match_id=%s
                """,
                (token, _utcnow(), _utcnow(), match_id),
            )
        logger.info(
            "spectator_token_rotated",
            extra={"match_id": str(match_id), "actor_slot": auth.slot},
        )
    return {"match_id": str(match_id), "spectator_token": token}


def authenticate_spectator_token(
    conn: psycopg.Connection, match_id: UUID, token: str
) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT match_id, spectator_token FROM matches WHERE match_id=%s",
            (match_id,),
        )
        row = cur.fetchone()
    if not row:
        raise ServiceError(404, "not_found", "Match not found")
    if not token or not row.get("spectator_token") or token != row["spectator_token"]:
        raise ServiceError(401, "unauthorized", "Missing or invalid spectator credential")
    return {"match_id": str(match_id)}


def get_map_window(
    conn: psycopg.Connection,
    match_id: UUID,
    q_min: int,
    q_max: int,
    r_min: int,
    r_max: int,
    max_hexes: int = 25000,
) -> dict[str, Any]:
    from mountain_wars.services import turns as turn_svc

    turn_svc.maybe_auto_resolve(conn, match_id)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT state, turn_number FROM matches WHERE match_id=%s",
            (match_id,),
        )
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match not found")
        turn = int(m.get("turn_number") or 0)
        cur.execute("SELECT radius FROM worlds WHERE match_id=%s", (match_id,))
        wrow = cur.fetchone()
        if not wrow:
            raise ServiceError(404, "not_found", "World not found for match")
        radius = int(wrow["radius"])

    coords: list[tuple[int, int]] = []
    for q in range(q_min, q_max + 1):
        for r in range(r_min, r_max + 1):
            if in_bounds(AxialCoord(q, r), radius):
                coords.append((q, r))
    if len(coords) > max_hexes:
        raise ServiceError(
            400,
            "bad_request",
            f"Requested window exceeds maximum hexes ({max_hexes})",
        )

    hexes: list[dict[str, Any]] = []
    if coords:
        qvals = [c[0] for c in coords]
        rvals = [c[1] for c in coords]
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                WITH win AS (
                  SELECT unnest(%s::int[]) AS q, unnest(%s::int[]) AS r
                )
                SELECT t.q, t.r, t.terrain, hs.owner_slot, dc.slot AS capital_player_slot
                FROM win w
                JOIN match_hex_terrain t ON t.match_id=%s AND t.q=w.q AND t.r=w.r
                LEFT JOIN hex_state hs ON hs.match_id=t.match_id AND hs.q=t.q AND hs.r=t.r
                LEFT JOIN designated_capitals dc ON dc.match_id=t.match_id AND dc.q=t.q AND dc.r=t.r
                """,
                (qvals, rvals, match_id),
            )
            hex_rows = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                WITH win AS (
                  SELECT unnest(%s::int[]) AS q, unnest(%s::int[]) AS r
                )
                SELECT tr.q, tr.r, tr.slot, tr.troop_id
                FROM win w
                JOIN troops tr ON tr.match_id=%s AND tr.q=w.q AND tr.r=w.r AND tr.alive=TRUE
                """,
                (qvals, rvals, match_id),
            )
            occ_rows = cur.fetchall()
        occ_map: dict[tuple[int, int], dict[int, list[str]]] = {}
        for tr in occ_rows:
            key = (int(tr["q"]), int(tr["r"]))
            slot_map = occ_map.setdefault(key, {})
            slot_map.setdefault(int(tr["slot"]), []).append(tr["troop_id"])

        entrenched_set: set[tuple[int, int, int]] = set()
        entrench_keys = [
            (int(row["q"]), int(row["r"]), int(row["owner_slot"]))
            for row in hex_rows
            if row.get("owner_slot") is not None
        ]
        if entrench_keys:
            eq = [k[0] for k in entrench_keys]
            er = [k[1] for k in entrench_keys]
            es = [k[2] for k in entrench_keys]
            with conn.cursor() as cur:
                cur.execute(
                    """
                    WITH wanted AS (
                      SELECT unnest(%s::int[]) q, unnest(%s::int[]) r, unnest(%s::int[]) slot
                    )
                    SELECT e.q, e.r, e.controlling_slot, e.control_start_turn
                    FROM wanted w
                    JOIN entrenchment_tenure e
                      ON e.match_id=%s AND e.q=w.q AND e.r=w.r AND e.controlling_slot=w.slot
                    """,
                    (eq, er, es, match_id),
                )
                for erow in cur.fetchall():
                    if turn >= int(erow[3]) + 4:
                        entrenched_set.add((int(erow[0]), int(erow[1]), int(erow[2])))

        for row in hex_rows:
            key = (int(row["q"]), int(row["r"]))
            owner_slot = row.get("owner_slot")
            cap_slot = row.get("capital_player_slot")
            occupants = []
            for s, tids in sorted(occ_map.get(key, {}).items()):
                occupants.append(
                    {
                        "player_id": player_id_for_slot(s),
                        "count": len(tids),
                        "troop_ids": sorted(tids),
                    }
                )
            ent = owner_slot is not None and (key[0], key[1], int(owner_slot)) in entrenched_set
            hexes.append(
                {
                    "hex": {"q": key[0], "r": key[1]},
                    "terrain": row["terrain"],
                    "owner_player_id": player_id_for_slot(int(owner_slot)) if owner_slot else None,
                    "capital_player_id": player_id_for_slot(int(cap_slot)) if cap_slot else None,
                    "occupants": occupants,
                    "entrenched": bool(ent),
                }
            )

    return {
        "window": {"q_min": q_min, "q_max": q_max, "r_min": r_min, "r_max": r_max},
        "hexes": hexes,
    }


def get_replay(conn: psycopg.Connection, match_id: UUID) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT match_id, state, result, winner_slot, initial_seed, end_reason
            FROM matches WHERE match_id=%s
            """,
            (match_id,),
        )
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match not found")
        state = m["state"]
        if state not in ("ACTIVE", "FINISHED"):
            raise ServiceError(
                409, "invalid_state", "Replay available for ACTIVE or FINISHED matches"
            )

        cur.execute(
            "SELECT turn_number, delta FROM turn_deltas WHERE match_id=%s ORDER BY turn_number",
            (match_id,),
        )
        deltas = cur.fetchall()
        cur.execute(
            """
            SELECT turn_number, slot, troop_id, action_type, payload
            FROM turn_actions WHERE match_id=%s ORDER BY turn_number, slot, troop_id
            """,
            (match_id,),
        )
        action_rows = cur.fetchall()
        cur.execute(
            """
            SELECT a.turn_number, a.attack_id, a.attacker_slot, a.defender_slot, a.kind,
                   s.step_index, s.dice_a, s.dice_b, s.pairs_a, s.pairs_b, s.status, s.outcome
            FROM attacks a
            LEFT JOIN combat_steps s ON s.match_id=a.match_id AND s.contest_id=a.contest_id
            WHERE a.match_id=%s
            ORDER BY a.turn_number, a.attack_id, s.step_index
            """,
            (match_id,),
        )
        dice_rows = cur.fetchall()

    actions_by_turn: dict[int, list[dict[str, Any]]] = {}
    for a in action_rows:
        tn = int(a["turn_number"])
        rec = {
            "player_id": player_id_for_slot(int(a["slot"])),
            "troop_id": a["troop_id"],
            "type": a["action_type"],
        }
        payload = a.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                payload = {}
        if isinstance(payload, dict):
            rec.update(payload)
        actions_by_turn.setdefault(tn, []).append(rec)

    dice_by_turn: dict[int, list[dict[str, Any]]] = {}
    for d in dice_rows:
        tn = int(d["turn_number"])
        dice_rec: dict[str, Any] = {
            "attack_id": d["attack_id"],
            "attacker_player_id": player_id_for_slot(int(d["attacker_slot"])),
            "kind": d.get("kind"),
        }
        if d.get("defender_slot") is not None:
            dice_rec["defender_player_id"] = player_id_for_slot(int(d["defender_slot"]))
        if d.get("step_index") is not None:
            dice_rec["step_index"] = int(d["step_index"])
            dice_rec["attacker_dice"] = d.get("dice_a") or []
            dice_rec["defender_dice"] = d.get("dice_b") or []
            dice_rec["pairs_a"] = d.get("pairs_a") or []
            dice_rec["pairs_b"] = d.get("pairs_b") or []
            dice_rec["step_status"] = d.get("status")
            if d.get("outcome") is not None:
                dice_rec["outcome"] = d.get("outcome")
        dice_by_turn.setdefault(tn, []).append(dice_rec)

    turns: list[dict[str, Any]] = []
    for drow in deltas:
        tn = int(drow["turn_number"])
        delta = drow.get("delta") or {}
        if isinstance(delta, str):
            try:
                delta = json.loads(delta)
            except Exception:
                delta = {}
        seed = delta.get("seed")
        turns.append(
            {
                "turn": tn,
                "seed": int(seed) if seed is not None else tn,
                "actions": actions_by_turn.get(tn, []),
                "dice_results": dice_by_turn.get(tn, []),
            }
        )

    winner_slot = m.get("winner_slot")
    result = m.get("result") or ("in_progress" if state == "ACTIVE" else "draw")
    return {
        "match_id": str(match_id),
        "state": state,
        "result": result,
        "end_reason": m.get("end_reason"),
        "winner_player_id": (
            player_id_for_slot(int(winner_slot)) if winner_slot is not None else None
        ),
        "initial_seed": int(m["initial_seed"]) if m.get("initial_seed") is not None else 0,
        "world_definition_ref": str(match_id),
        "turns": turns,
    }


def get_match_bot_stats(conn: psycopg.Connection, match_id: UUID, bot_id: str) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT state, result, winner_slot FROM matches WHERE match_id=%s", (match_id,))
        m = cur.fetchone()
        if not m:
            raise ServiceError(404, "not_found", "Match or bot not found")
        cur.execute(
            "SELECT slot, bot_id FROM match_players WHERE match_id=%s AND bot_id=%s",
            (match_id, bot_id),
        )
        p = cur.fetchone()
        if not p:
            raise ServiceError(404, "not_found", "Match or bot not found")
        slot = int(p["slot"])
        cur.execute(
            """
            SELECT turn_number, COUNT(*) AS n
            FROM turn_actions WHERE match_id=%s AND slot=%s
            GROUP BY turn_number ORDER BY turn_number
            """,
            (match_id, slot),
        )
        actions_per_turn = [int(r["n"]) for r in cur.fetchall()]
    result = "in_progress"
    if m.get("result") == "win":
        result = "win" if m.get("winner_slot") == slot else "loss"
    elif m.get("result") in ("draw", "cancelled"):
        result = str(m["result"])
    return {
        "match_id": str(match_id),
        "bot_id": bot_id,
        "player_id": player_id_for_slot(slot),
        "actions_per_turn": actions_per_turn,
        "time_to_submit_percentiles_ms": {"p50": 0, "p95": 0, "p99": 0},
        "timeout_count": 0,
        "combat_outcomes": {
            "attacks_won": 0,
            "attacks_lost": 0,
            "defenses_won": 0,
            "defenses_lost": 0,
        },
        "result": result,
    }


def get_aggregate_bot_stats(conn: psycopg.Connection, bot_id: str) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT 1 FROM bots WHERE bot_id=%s", (bot_id,))
        if not cur.fetchone():
            raise ServiceError(404, "not_found", "Bot not found")
        cur.execute(
            """
            SELECT mp.match_id, mp.slot, m.result, m.winner_slot
            FROM match_players mp
            JOIN matches m ON m.match_id=mp.match_id
            WHERE mp.bot_id=%s
            ORDER BY m.created_at
            """,
            (bot_id,),
        )
        rows = cur.fetchall()
    matches_played = len(rows)
    wins = 0
    trends: list[dict[str, Any]] = []
    for r in rows:
        slot = int(r["slot"])
        result = "in_progress"
        if r.get("result") == "win":
            result = "win" if r.get("winner_slot") == slot else "loss"
        elif r.get("result") in ("draw", "cancelled"):
            result = str(r["result"])
        if result == "win":
            wins += 1
        with conn.cursor() as cur2:
            cur2.execute(
                """
                SELECT COUNT(*)::float / GREATEST(COUNT(DISTINCT turn_number),1)
                FROM turn_actions WHERE match_id=%s AND slot=%s
                """,
                (r["match_id"], slot),
            )
            avg_row = cur2.fetchone()
        avg_actions = float(avg_row[0]) if avg_row and avg_row[0] is not None else 0.0
        trends.append(
            {
                "match_id": str(r["match_id"]),
                "result": result,
                "actions_per_turn_avg": avg_actions,
                "timeout_count": 0,
            }
        )
    win_rate = (wins / matches_played) if matches_played else 0.0
    return {
        "bot_id": bot_id,
        "matches_played": matches_played,
        "win_rate": win_rate,
        "per_match_trends": trends,
    }
