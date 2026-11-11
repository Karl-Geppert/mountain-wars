"""World definition serialization and loading."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mountain_wars.world.model import WorldDefinition


def dumps_definition(world: WorldDefinition) -> str:
    return json.dumps(world.to_dict(), sort_keys=False, separators=(",", ":"))


def loads_definition(text: str) -> WorldDefinition:
    data: Any = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("world definition must be a JSON object")
    return WorldDefinition.from_dict(data)


def save_definition(world: WorldDefinition, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dumps_definition(world) + "\n", encoding="utf-8")
    return p


def load_definition(path: str | Path) -> WorldDefinition:
    p = Path(path)
    return loads_definition(p.read_text(encoding="utf-8"))
