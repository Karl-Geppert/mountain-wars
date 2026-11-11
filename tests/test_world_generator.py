"""Tests for world generation and validation (M1/2.2-2.6)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from mountain_wars.world.coords import AxialCoord, in_bounds
from mountain_wars.world.definition import load_definition, save_definition
from mountain_wars.world.generator import generate_world
from mountain_wars.world.model import HexTile, Terrain, WorldDefinition
from mountain_wars.world.validation import (
    UnreachableCapitalsError,
    WorldValidationError,
    validate_capital_placement,
    validate_fords,
    validate_reachability,
    validate_world,
)


def _all_land_world(radius: int, player_count: int = 2, seed: int = 1) -> WorldDefinition:
    from mountain_wars.world.coords import all_coords

    hexes = {c: HexTile(coord=c, terrain=Terrain.LAND) for c in all_coords(radius)}
    return WorldDefinition(
        radius=radius,
        seed=seed,
        water_ratio=0.0,
        player_count=player_count,
        hexes=hexes,
    )


def save_and_dump(world: WorldDefinition) -> str:
    return json.dumps(world.to_dict(), sort_keys=True, separators=(",", ":"))


def test_deterministic_generation_same_seed_and_params() -> None:
    w1 = generate_world(seed=123, radius=6, player_count=3, water_ratio=0.25)
    w2 = generate_world(seed=123, radius=6, player_count=3, water_ratio=0.25)
    assert w1.to_dict() == w2.to_dict()
    assert save_and_dump(w1) == save_and_dump(w2)


def test_generated_world_basic_properties_and_bounds() -> None:
    r = 6
    w = generate_world(seed=7, radius=r, player_count=4, water_ratio=0.25)
    assert w.radius == r
    assert all(in_bounds(c, r) for c in w.hexes)
    assert len(w.hexes) == 3 * r * (r + 1) + 1
    caps = w.capital_coords_by_slot()
    assert set(caps.keys()) == {1, 2, 3, 4}
    validate_world(w)


def test_capital_placement_rejects_too_close_and_too_far() -> None:
    world = _all_land_world(radius=10, player_count=2)
    # place capitals too close
    world.hexes[AxialCoord(0, 0)] = HexTile(
        coord=AxialCoord(0, 0), terrain=Terrain.CITY, capital_slot=1
    )
    world.hexes[AxialCoord(1, 0)] = HexTile(
        coord=AxialCoord(1, 0), terrain=Terrain.CITY, capital_slot=2
    )
    with pytest.raises(WorldValidationError, match="too close"):
        validate_capital_placement(world)

    world2 = _all_land_world(radius=10, player_count=2)
    # too far (distance 10 > 7.5 for 0.75*10)
    world2.hexes[AxialCoord(-5, 0)] = HexTile(
        coord=AxialCoord(-5, 0), terrain=Terrain.CITY, capital_slot=1
    )
    world2.hexes[AxialCoord(5, 0)] = HexTile(
        coord=AxialCoord(5, 0), terrain=Terrain.CITY, capital_slot=2
    )
    with pytest.raises(WorldValidationError, match="too far"):
        validate_capital_placement(world2)


def test_capitals_must_be_in_bounds_and_on_land() -> None:
    world = _all_land_world(radius=3, player_count=2)
    world.hexes[AxialCoord(0, 0)] = HexTile(
        coord=AxialCoord(0, 0), terrain=Terrain.CITY, capital_slot=1
    )
    # capital on water should be rejected
    world.hexes[AxialCoord(2, -1)] = HexTile(
        coord=AxialCoord(2, -1), terrain=Terrain.WATER, capital_slot=2
    )
    with pytest.raises(WorldValidationError, match="must be on land"):
        validate_capital_placement(world)


def test_ford_must_be_water_and_have_opposite_land_adjacency() -> None:
    world = _all_land_world(radius=3, player_count=2)
    # valid setup for other validations: place capitals far enough apart on land
    world.hexes[AxialCoord(-2, 0)] = HexTile(
        coord=AxialCoord(-2, 0), terrain=Terrain.CITY, capital_slot=1
    )
    world.hexes[AxialCoord(2, 0)] = HexTile(
        coord=AxialCoord(2, 0), terrain=Terrain.CITY, capital_slot=2
    )

    # ford on land invalid
    world.hexes[AxialCoord(0, 0)] = HexTile(
        coord=AxialCoord(0, 0), terrain=Terrain.LAND, is_ford=True
    )
    with pytest.raises(WorldValidationError, match="must be a water hex"):
        validate_fords(world)

    # water ford without opposite-side land adjacency
    world.hexes[AxialCoord(0, 0)] = HexTile(
        coord=AxialCoord(0, 0), terrain=Terrain.WATER, is_ford=True
    )
    # surround to avoid opposite land pairs: make all neighbors water
    neighbor_coords = [
        AxialCoord(1, 0),
        AxialCoord(1, -1),
        AxialCoord(0, -1),
        AxialCoord(-1, 0),
        AxialCoord(-1, 1),
        AxialCoord(0, 1),
    ]
    for n in neighbor_coords:
        if in_bounds(n, world.radius):
            world.hexes[n] = HexTile(coord=n, terrain=Terrain.WATER)
    with pytest.raises(WorldValidationError, match="opposite sides"):
        validate_fords(world)

    # valid ford: water with land on opposite sides (east-west)
    world2 = _all_land_world(radius=3, player_count=2)
    world2.hexes[AxialCoord(-2, 0)] = HexTile(
        coord=AxialCoord(-2, 0), terrain=Terrain.CITY, capital_slot=1
    )
    world2.hexes[AxialCoord(2, 0)] = HexTile(
        coord=AxialCoord(2, 0), terrain=Terrain.CITY, capital_slot=2
    )
    world2.hexes[AxialCoord(0, 0)] = HexTile(
        coord=AxialCoord(0, 0), terrain=Terrain.WATER, is_ford=True
    )
    world2.hexes[AxialCoord(1, 0)] = HexTile(coord=AxialCoord(1, 0), terrain=Terrain.LAND)
    world2.hexes[AxialCoord(-1, 0)] = HexTile(coord=AxialCoord(-1, 0), terrain=Terrain.LAND)
    validate_fords(world2)  # should not raise


def test_reachability_rejects_isolated_capital_and_reports_unreachable() -> None:
    world = _all_land_world(radius=4, player_count=2)
    world.hexes[AxialCoord(-3, 0)] = HexTile(
        coord=AxialCoord(-3, 0), terrain=Terrain.CITY, capital_slot=1
    )
    world.hexes[AxialCoord(3, 0)] = HexTile(
        coord=AxialCoord(3, 0), terrain=Terrain.CITY, capital_slot=2
    )
    # create water barrier: set column q=1 to water (not ford)
    for r in range(-4, 5):
        c = AxialCoord(1, r)
        if in_bounds(c, world.radius):
            world.hexes[c] = HexTile(coord=c, terrain=Terrain.WATER)
    with pytest.raises(UnreachableCapitalsError) as excinfo:
        validate_reachability(world)
    assert excinfo.value.unreachable
    assert set(excinfo.value.unreachable) & {1, 2}


def test_cli_writes_definition_file_server_can_load(tmp_path: Path) -> None:
    out = tmp_path / "world.json"
    cmd = [
        sys.executable,
        "-m",
        "mountain_wars.world.cli",
        "--seed",
        "99",
        "--radius",
        "5",
        "--player-count",
        "2",
        "--water-ratio",
        "0.2",
        "--output",
        str(out),
    ]
    repo_root = Path(__file__).resolve().parents[1]
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=repo_root)
    assert result.returncode == 0, result.stderr + result.stdout
    assert out.exists()
    loaded = load_definition(out)
    assert loaded.seed == 99
    assert loaded.radius == 5
    assert loaded.player_count == 2
    validate_world(loaded)

    # in-server path: generate_world returns definition that can be saved/loaded
    world = generate_world(seed=99, radius=5, player_count=2, water_ratio=0.2)
    p2 = tmp_path / "world2.json"
    save_definition(world, p2)
    loaded2 = load_definition(p2)
    assert loaded2.to_dict()["hexes"]
    validate_world(loaded2)
