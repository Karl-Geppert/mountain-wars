"""ID and token generation helpers."""

from __future__ import annotations

import secrets
import uuid


def new_bot_id() -> str:
    return f"bot_{secrets.token_hex(4)}"


def new_bot_secret() -> str:
    return f"sec_{secrets.token_urlsafe(24)}"


def new_match_token() -> str:
    return f"mtok_{secrets.token_urlsafe(24)}"


def new_match_id() -> uuid.UUID:
    return uuid.uuid4()


def new_spectator_token(match_id: str) -> str:
    short = match_id.replace("-", "")[:8]
    return f"stok_{short}_{secrets.token_hex(8)}"


def new_attack_id() -> str:
    return f"atk_{secrets.token_hex(4)}"


def player_id_for_slot(slot: int) -> str:
    return f"p_{slot}"
