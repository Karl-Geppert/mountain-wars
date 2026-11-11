"""Validation for world definitions (bounds, capitals, fords, reachability)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from mountain_wars.world.coords import AxialCoord, hex_distance, in_bounds, in_bounds_neighbors
from mountain_wars.world.model import Terrain, WorldDefinition


class WorldValidationError(ValueError):
    """Raised when a world definition is invalid."""


@dataclass(frozen=True, slots=True)
class UnreachableCapitalsError(WorldValidationError):
    unreachable: tuple[int, ...]
    message: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


def validate_bounds(world: WorldDefinition) -> None:
    for coord, tile in world.hexes.items():
        if coord != tile.coord:
            raise WorldValidationError(f"hex key {coord.to_tuple()} does not match tile coord")
        if not in_bounds(coord, world.radius):
            raise WorldValidationError(f"hex {coord.to_tuple()} is out of bounds")


def validate_fords(world: WorldDefinition) -> None:
    for coord, tile in world.hexes.items():
        if not tile.is_ford:
            continue
        if tile.terrain != Terrain.WATER:
            raise WorldValidationError(f"ford at {coord.to_tuple()} must be a water hex")
        # ford must be adjacent to land on at least one hex on each of two opposite sides
        # and exactly one hex wide (single hex). Check opposite direction pairs.
        has_opposite_land = False
        for i in range(3):
            a = AxialCoord(coord.q + _DIRS[i].q, coord.r + _DIRS[i].r)
            b = AxialCoord(coord.q + _DIRS[i + 3].q, coord.r + _DIRS[i + 3].r)
            if _is_land(world, a) and _is_land(world, b):
                has_opposite_land = True
                break
        if not has_opposite_land:
            raise WorldValidationError(
                f"ford at {coord.to_tuple()} must be adjacent to land on opposite sides"
            )


# local copy of directions in opposite-pair order: 0-3,1-4,2-5
_DIRS = (
    AxialCoord(1, 0),
    AxialCoord(1, -1),
    AxialCoord(0, -1),
    AxialCoord(-1, 0),
    AxialCoord(-1, 1),
    AxialCoord(0, 1),
)


def _is_land(world: WorldDefinition, coord: AxialCoord) -> bool:
    tile = world.hexes.get(coord)
    return tile is not None and tile.terrain in (Terrain.LAND, Terrain.CITY)


def validate_capital_placement(
    world: WorldDefinition,
    *,
    min_sep_ratio: float | None = None,
    max_sep_ratio: float | None = None,
) -> None:
    capitals = world.capital_coords_by_slot()
    expected_slots = set(range(1, world.player_count + 1))
    if set(capitals.keys()) != expected_slots:
        raise WorldValidationError(
            f"expected capitals for slots {sorted(expected_slots)}, got {sorted(capitals.keys())}"
        )
    for slot, coord in capitals.items():
        tile = world.hexes.get(coord)
        if tile is None or not in_bounds(coord, world.radius):
            raise WorldValidationError(f"capital for slot {slot} is out of bounds")
        if tile.terrain == Terrain.WATER:
            raise WorldValidationError(f"capital for slot {slot} must be on land")
        if tile.capital_slot != slot:
            raise WorldValidationError(f"capital tile mismatch for slot {slot}")

    min_ratio = world.capital_min_sep_ratio if min_sep_ratio is None else min_sep_ratio
    max_ratio = world.capital_max_sep_ratio if max_sep_ratio is None else max_sep_ratio
    min_dist = min_ratio * world.radius
    max_dist = max_ratio * world.radius
    slots = sorted(capitals.keys())
    for i, a in enumerate(slots):
        for b in slots[i + 1 :]:
            d = hex_distance(capitals[a], capitals[b])
            if d < min_dist:
                raise WorldValidationError(
                    f"capitals for slots {a} and {b} too close: distance {d} < {min_dist}"
                )
            if d > max_dist:
                raise WorldValidationError(
                    f"capitals for slots {a} and {b} too far: distance {d} > {max_dist}"
                )


def is_passable(world: WorldDefinition, coord: AxialCoord) -> bool:
    tile = world.hexes.get(coord)
    if tile is None:
        return False
    if tile.terrain == Terrain.LAND or tile.terrain == Terrain.CITY:
        return True
    if tile.terrain == Terrain.WATER and tile.is_ford:
        return True
    return False


def validate_reachability(world: WorldDefinition) -> None:
    capitals = world.capital_coords_by_slot()
    slots = sorted(capitals.keys())
    if len(slots) <= 1:
        return
    # reachability of all capitals from first via land + ford
    start = capitals[slots[0]]
    reachable = _reachable_passable(world, start)
    if any(capitals[s] not in reachable for s in slots):
        # report unreachable capitals (slots) - not reachable from every other
        unreachable_set: set[int] = set()
        for s in slots:
            reached = _reachable_passable(world, capitals[s])
            for t in slots:
                if capitals[t] not in reached:
                    unreachable_set.add(t)
        ordered = tuple(sorted(unreachable_set))
        raise UnreachableCapitalsError(
            unreachable=ordered,
            message=f"unreachable capitals: {list(ordered)}",
        )


def _reachable_passable(world: WorldDefinition, start: AxialCoord) -> set[AxialCoord]:
    if not is_passable(world, start):
        return set()
    seen: set[AxialCoord] = {start}
    q: deque[AxialCoord] = deque([start])
    while q:
        cur = q.popleft()
        for nb in in_bounds_neighbors(cur, world.radius):
            if nb in seen:
                continue
            if is_passable(world, nb):
                seen.add(nb)
                q.append(nb)
    return seen


def validate_world(world: WorldDefinition) -> None:
    validate_bounds(world)
    validate_fords(world)
    validate_capital_placement(world)
    validate_reachability(world)
