"""DB-backed integration tests for M3 (match lifecycle & identity)."""

from __future__ import annotations

from uuid import UUID

import pytest

from mountain_wars.db.migrate import apply_migrations
from mountain_wars.services import matches as svc
from mountain_wars.services.matches import ServiceError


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
        "match_players",
        "worlds",
        "matches",
    ]:
        conn.execute(f"DELETE FROM {table} WHERE match_id = %s", (match_id,))


def _create_req(*, seed: int = 1, radius: int = 6, player_count: int = 2, stp: int = 3):
    return {
        "world": {"seed": seed, "generator": {"size": radius, "water_ratio": 0.1}},
        "player_count": player_count,
        "mode": "domination",
        "turn_length_seconds": 30,
        "starting_troops_per_player": stp,
    }


@pytest.mark.db
def test_create_join_start_initial_state_partial_roster(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn, name="b1")
    b2 = svc.register_bot(db_conn, name="b2")
    created = svc.create_match(
        db_conn,
        request=_create_req(player_count=3, stp=3),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        auth_creator = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        started = svc.start_match(db_conn, match_id, auth_creator)
        assert started["state"] == "ACTIVE"
        assert started["effective_player_count"] == 2
        assert started["turn"] == 1

        # initial state: 3 troops per joined player, capital-only ownership, tenure
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT slot, COUNT(*) FROM troops WHERE match_id = %s GROUP BY slot ORDER BY slot",
                (match_id,),
            )
            assert cur.fetchall() == [(1, 3), (2, 3)]
            cur.execute(
                """
                SELECT slot, owned_hexes
                FROM owned_hex_counters
                WHERE match_id = %s AND slot IN (1,2,3)
                ORDER BY slot
                """,
                (match_id,),
            )
            assert cur.fetchall() == [(1, 1), (2, 1), (3, 0)]
            cur.execute(
                "SELECT COUNT(*) FROM designated_capitals WHERE match_id = %s",
                (match_id,),
            )
            row = cur.fetchone()
            assert row is not None and row[0] == 2
            cur.execute(
                """
                SELECT COUNT(*)
                FROM entrenchment_tenure
                WHERE match_id = %s AND control_start_turn = 1
                """,
                (match_id,),
            )
            row = cur.fetchone()
            assert row is not None and row[0] == 2
        # state endpoint returns own troops and visible hexes
        state1 = svc.get_state(db_conn, match_id, auth_creator)
        assert state1["turn"] == 1
        assert len(state1["troops"]) == 3
        assert state1["visible_hexes"]
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_auth_and_cross_match_rejected(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn)
    b2 = svc.register_bot(db_conn)
    m1 = svc.create_match(
        db_conn,
        request=_create_req(seed=10),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    m2 = svc.create_match(
        db_conn,
        request=_create_req(seed=11),
        creator_bot_id=b2["bot_id"],
        creator_secret=b2["secret"],
    )
    id1, id2 = UUID(m1["match_id"]), UUID(m2["match_id"])
    try:
        svc.join_match(db_conn, id1, b2["bot_id"], b2["secret"])
        svc.join_match(db_conn, id2, b1["bot_id"], b1["secret"])
        auth_m1 = svc.authenticate_match_token(db_conn, id1, m1["credentials"]["match_token"])
        svc.start_match(db_conn, id1, auth_m1)
        # cross-match credential rejected
        with pytest.raises(ServiceError) as exc:
            svc.authenticate_match_token(db_conn, id2, m1["credentials"]["match_token"])
        assert exc.value.status_code == 403
        assert exc.value.code == "cross_match_credential"
        # invalid token
        with pytest.raises(ServiceError) as exc:
            svc.authenticate_match_token(db_conn, id1, "mtok_bad")
        assert exc.value.status_code == 401
    finally:
        _cleanup_match(db_conn, id1)
        _cleanup_match(db_conn, id2)


@pytest.mark.db
def test_lobby_join_start_rules(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn)
    b2 = svc.register_bot(db_conn)
    b3 = svc.register_bot(db_conn)
    created = svc.create_match(
        db_conn,
        request=_create_req(player_count=2),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        # cannot start with <2
        auth_creator = svc.authenticate_match_token(
            db_conn, match_id, created["credentials"]["match_token"]
        )
        with pytest.raises(ServiceError) as exc:
            svc.start_match(db_conn, match_id, auth_creator)
        assert exc.value.status_code == 409
        assert exc.value.code == "invalid_state"

        svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        # full -> cannot join
        with pytest.raises(ServiceError) as exc:
            svc.join_match(db_conn, match_id, b3["bot_id"], b3["secret"])
        assert exc.value.status_code == 409
        assert exc.value.code == "match_not_joinable"

        svc.start_match(db_conn, match_id, auth_creator)
        # cannot join after ACTIVE
        b4 = svc.register_bot(db_conn)
        with pytest.raises(ServiceError) as exc:
            svc.join_match(db_conn, match_id, b4["bot_id"], b4["secret"])
        assert exc.value.status_code == 409
    finally:
        _cleanup_match(db_conn, match_id)


@pytest.mark.db
def test_lobby_expiry(db_conn) -> None:
    apply_migrations(db_conn)
    b1 = svc.register_bot(db_conn)
    created = svc.create_match(
        db_conn,
        request=_create_req(),
        creator_bot_id=b1["bot_id"],
        creator_secret=b1["secret"],
    )
    match_id = UUID(created["match_id"])
    try:
        # force expiry in past
        db_conn.execute(
            "UPDATE matches SET lobby_expires_at = NOW() - INTERVAL '1 hour' WHERE match_id = %s",
            (match_id,),
        )
        m = svc.get_match(db_conn, match_id)
        assert m["state"] == "CANCELLED"
        b2 = svc.register_bot(db_conn)
        with pytest.raises(ServiceError) as exc:
            svc.join_match(db_conn, match_id, b2["bot_id"], b2["secret"])
        assert exc.value.code == "match_not_joinable"
    finally:
        _cleanup_match(db_conn, match_id)
