"""Seeded deterministic world generation."""

from __future__ import annotations

import random
from collections import deque

from mountain_wars.world.coords import AxialCoord, all_coords, hex_distance, in_bounds_neighbors
from mountain_wars.world.model import HexTile, Terrain, WorldDefinition
from mountain_wars.world.validation import (
    UnreachableCapitalsError,
    is_passable,
    validate_world,
)

_DIRS = (
    AxialCoord(1, 0),
    AxialCoord(1, -1),
    AxialCoord(0, -1),
    AxialCoord(-1, 0),
    AxialCoord(-1, 1),
    AxialCoord(0, 1),
)


class WorldGenerationError(ValueError):
    """Raised when a world cannot be generated with given parameters."""


def generate_world(
    *,
    seed: int,
    radius: int,
    player_count: int,
    water_ratio: float = 0.25,
    capital_min_sep_ratio: float = 0.25,
    capital_max_sep_ratio: float = 0.75,
    max_attempts: int = 200,
) -> WorldDefinition:
    """Generate a deterministic, validated world definition."""

    if radius < 1:
        raise WorldGenerationError("radius must be >= 1")
    if player_count < 2 or player_count > 4:
        raise WorldGenerationError("player_count must be between 2 and 4")
    if not (0.0 <= water_ratio < 1.0):
        raise WorldGenerationError("water_ratio must be in [0.0, 1.0)")

    rng = random.Random(seed)
    coords = list(all_coords(radius))

    for _ in range(max_attempts):
        hexes: dict[AxialCoord, HexTile] = {}
        for coord in coords:
            terrain = Terrain.WATER if rng.random() < water_ratio else Terrain.LAND
            hexes[coord] = HexTile(coord=coord, terrain=terrain)

        world = WorldDefinition(
            radius=radius,
            seed=seed,
            water_ratio=water_ratio,
            player_count=player_count,
            hexes=hexes,
            capital_min_sep_ratio=capital_min_sep_ratio,
            capital_max_sep_ratio=capital_max_sep_ratio,
        )

        try:
            _place_capitals(world, rng)
            _ensure_ford_connectivity(world)
            validate_world(world)
            return world
        except (WorldGenerationError, UnreachableCapitalsError):
            # deterministic retry: continue using same RNG stream (varies attempts)
            continue

    # Final deterministic attempt with a fresh deterministic strategy: all land fallback then place.
    rng = random.Random(seed)
    hexes = {coord: HexTile(coord=coord, terrain=Terrain.LAND) for coord in coords}
    # apply water except keep some land; deterministic pass
    for coord in coords:
        if rng.random() < water_ratio:
            hexes[coord] = HexTile(coord=coord, terrain=Terrain.LAND)
        # prefer land to satisfy constraints; we'll reassign water lightly
    # simple deterministic: mark every nth as water in order if over? easier: rebuild
    hexes = {coord: HexTile(coord=coord, terrain=Terrain.LAND) for coord in coords}
    world = WorldDefinition(
        radius=radius,
        seed=seed,
        water_ratio=water_ratio,
        player_count=player_count,
        hexes=hexes,
        capital_min_sep_ratio=capital_min_sep_ratio,
        capital_max_sep_ratio=capital_max_sep_ratio,
    )
    _place_capitals(world, random.Random(seed))
    protected = set(world.capital_coords_by_slot().values())
    _apply_water_ratio(world, random.Random(seed + 1), protected=protected)
    _ensure_ford_connectivity(world)
    validate_world(world)
    return world


def _apply_water_ratio(
    world: WorldDefinition, rng: random.Random, protected: set[AxialCoord]
) -> None:
    coords = [c for c in sorted(world.hexes.keys(), key=lambda c: (c.q, c.r)) if c not in protected]
    target = int(round(len(world.hexes) * world.water_ratio))
    rng.shuffle(coords)
    count = 0
    for coord in coords:
        if count >= target:
            break
        tile = world.hexes[coord]
        if tile.capital_slot is not None:
            continue
        world.hexes[coord] = HexTile(coord=coord, terrain=Terrain.WATER)
        count += 1


def _place_capitals(world: WorldDefinition, rng: random.Random) -> None:
    slots = list(range(1, world.player_count + 1))
    land_coords = [c for c, t in world.hexes.items() if t.terrain == Terrain.LAND]
    if len(land_coords) < len(slots):
        raise WorldGenerationError("not enough land hexes for capitals")
    min_dist = world.capital_min_sep_ratio * world.radius
    max_dist = world.capital_max_sep_ratio * world.radius
    candidates = list(land_coords)
    rng.shuffle(candidates)

    chosen: dict[int, AxialCoord] = {}

    def backtrack(i: int, pool: list[AxialCoord]) -> bool:
        if i == len(slots):
            return True
        # try candidates in deterministic shuffled order
        for idx, coord in enumerate(pool):
            ok = True
            for prev in chosen.values():
                d = hex_distance(coord, prev)
                if d < min_dist or d > max_dist:
                    ok = False
                    break
            if not ok:
                continue
            chosen[slots[i]] = coord
            # small pruning: remove coord
            next_pool = pool[:idx] + pool[idx + 1 :]
            if backtrack(i + 1, next_pool):
                return True
            del chosen[slots[i]]
        return False

    # limit pool size for performance
    pool = candidates[: min(len(candidates), 300)]
    if not backtrack(0, pool):
        # try looser search over all land in order
        chosen.clear()
        pool2 = sorted(land_coords, key=lambda c: (c.q, c.r))
        rng.shuffle(pool2)
        if not backtrack(0, pool2[: min(len(pool2), 500)]):
            raise WorldGenerationError("could not place capitals satisfying separation constraints")

    # designate one city as a capital per player slot (terrain CITY, on land)
    for slot, coord in chosen.items():
        world.hexes[coord] = HexTile(coord=coord, terrain=Terrain.CITY, capital_slot=slot)


def _is_land_tile(tile: HexTile | None) -> bool:
    return tile is not None and tile.terrain in (Terrain.LAND, Terrain.CITY)


def _eligible_ford(world: WorldDefinition, coord: AxialCoord) -> bool:
    tile = world.hexes.get(coord)
    if tile is None or tile.terrain != Terrain.WATER or tile.is_ford:
        return False
    # adjacent to land on opposite sides
    for i in range(3):
        a = AxialCoord(coord.q + _DIRS[i].q, coord.r + _DIRS[i].r)
        b = AxialCoord(coord.q + _DIRS[i + 3].q, coord.r + _DIRS[i + 3].r)
        ta = world.hexes.get(a)
        tb = world.hexes.get(b)
        if _is_land_tile(ta) and _is_land_tile(tb):
            return True
    return False


def _ensure_ford_connectivity(world: WorldDefinition) -> None:
    capitals = world.capital_coords_by_slot()
    if len(capitals) <= 1:
        return
    # try to connect by flagging eligible water as fords until all reachable
    for _ in range(len(world.hexes)):
        if _all_capitals_reachable(world):
            return
        changed = False
        for coord in sorted(world.hexes.keys(), key=lambda c: (c.q, c.r)):
            if _eligible_ford(world, coord):
                tile = world.hexes[coord]
                world.hexes[coord] = HexTile(
                    coord=coord, terrain=Terrain.WATER, is_ford=True, capital_slot=tile.capital_slot
                )
                changed = True
                if _all_capitals_reachable(world):
                    return
        if not changed:
            break
    if not _all_capitals_reachable(world):
        # report unreachable capitals via validation logic
        from mountain_wars.world.validation import validate_reachability

        validate_reachability(world)


def _all_capitals_reachable(world: WorldDefinition) -> bool:
    capitals = world.capital_coords_by_slot()
    slots = sorted(capitals.keys())
    if len(slots) <= 1:
        return True
    start = capitals[slots[0]]
    reached = _reachable_from(world, start)
    return all(capitals[s] in reached for s in slots)


def _reachable_from(world: WorldDefinition, start: AxialCoord) -> set[AxialCoord]:
    if not is_passable(world, start):
        return set()
    seen: set[AxialCoord] = {start}
    q: deque[AxialCoord] = deque([start])
    while q:
        cur = q.popleft()
        for nb in in_bounds_neighbors(cur, world.radius):
            if nb in seen or not is_passable(world, nb):
                continue
            seen.add(nb)
            q.append(nb)
    return seen
