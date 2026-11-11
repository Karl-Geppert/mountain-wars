"""World model types and JSON definition structures."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from mountain_wars.world.coords import AxialCoord


class Terrain(StrEnum):
    LAND = "land"
    WATER = "water"
    CITY = "city"


@dataclass(frozen=True, slots=True)
class HexTile:
    coord: AxialCoord
    terrain: Terrain
    is_ford: bool = False
    capital_slot: int | None = None  # designated capital for slot (1-based) in definition

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "q": self.coord.q,
            "r": self.coord.r,
            "terrain": self.terrain.value,
        }
        if self.is_ford:
            data["is_ford"] = True
        if self.capital_slot is not None:
            data["capital_slot"] = self.capital_slot
        return data

    @staticmethod
    def from_dict(data: dict[str, Any]) -> HexTile:
        terrain = Terrain(data["terrain"])
        cap = data.get("capital_slot")
        return HexTile(
            coord=AxialCoord(int(data["q"]), int(data["r"])),
            terrain=terrain,
            is_ford=bool(data.get("is_ford", False)),
            capital_slot=(int(cap) if cap is not None else None),
        )


@dataclass(slots=True)
class WorldDefinition:
    radius: int
    seed: int
    water_ratio: float
    player_count: int
    hexes: dict[AxialCoord, HexTile]
    capital_min_sep_ratio: float = 0.25
    capital_max_sep_ratio: float = 0.75

    @property
    def size(self) -> int:
        return self.radius

    def capital_coords_by_slot(self) -> dict[int, AxialCoord]:
        capitals: dict[int, AxialCoord] = {}
        for tile in self.hexes.values():
            if tile.capital_slot is not None:
                capitals[tile.capital_slot] = tile.coord
        return dict(sorted(capitals.items()))

    def to_dict(self) -> dict[str, Any]:
        # deterministic ordering by (q,r)
        ordered = sorted(self.hexes.keys(), key=lambda c: (c.q, c.r))
        hex_list = [self.hexes[c].to_dict() for c in ordered]
        return {
            "version": 1,
            "seed": self.seed,
            "radius": self.radius,
            "size": self.radius,
            "water_ratio": self.water_ratio,
            "player_count": self.player_count,
            "capital_min_sep_ratio": self.capital_min_sep_ratio,
            "capital_max_sep_ratio": self.capital_max_sep_ratio,
            "hexes": hex_list,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> WorldDefinition:
        raw_radius = data.get("radius", data.get("size"))
        if raw_radius is None:
            raise ValueError("world definition missing radius/size")
        radius = int(raw_radius)
        hexes: dict[AxialCoord, HexTile] = {}
        for item in data.get("hexes", []):
            tile = HexTile.from_dict(item)
            hexes[tile.coord] = tile
        return WorldDefinition(
            radius=radius,
            seed=int(data.get("seed", 0)),
            water_ratio=float(data.get("water_ratio", 0.25)),
            player_count=int(data.get("player_count", 2)),
            hexes=hexes,
            capital_min_sep_ratio=float(data.get("capital_min_sep_ratio", 0.25)),
            capital_max_sep_ratio=float(data.get("capital_max_sep_ratio", 0.75)),
        )
