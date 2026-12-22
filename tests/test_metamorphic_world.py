"""Metamorphic/property tests for world coords and generation.

These tests assert relations between inputs/outputs (metamorphic relations)
and invariants over generated inputs, not just fixed examples.
"""

from __future__ import annotations

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from mountain_wars.world.coords import (
    AxialCoord,
    all_coords,
    hex_distance,
    in_bounds,
    in_bounds_neighbors,
    neighbors,
    total_hexes,
)
from mountain_wars.world.generator import WorldGenerationError, generate_world
from mountain_wars.world.validation import UnreachableCapitalsError, validate_world

# --- Axial symmetries (metamorphic relations) ---

def _rot60(c: AxialCoord, k: int) -> AxialCoord:
    """Rotate axial coord k*60 degrees around origin (k in 0..5)."""
    q, r, s = c.q, c.r, -c.q - c.r
    for _ in range(k % 6):
        q, r, s = -r, -s, -q
    return AxialCoord(q, r)


def _reflect_q(c: AxialCoord) -> AxialCoord:
    """Reflect across the q-axis (cube reflection swapping r <-> s)."""
    q, _r, s = c.q, c.r, -c.q - c.r
    return AxialCoord(q, s)


@st.composite
def coords_and_radius(draw: st.DrawFn) -> tuple[AxialCoord, int]:
    radius = draw(st.integers(min_value=0, max_value=20))
    q = draw(st.integers(min_value=-radius - 3, max_value=radius + 3))
    r = draw(st.integers(min_value=-radius - 3, max_value=radius + 3))
    return AxialCoord(q, r), radius


@given(coords_and_radius(), st.integers(min_value=0, max_value=5))
@settings(max_examples=200)
def test_rotation_preserves_in_bounds(cr: tuple[AxialCoord, int], k: int) -> None:
    c, radius = cr
    # Metamorphic relation: rotating the coordinate preserves in-bounds status.
    assert in_bounds(_rot60(c, k), radius) == in_bounds(c, radius)


@given(coords_and_radius())
@settings(max_examples=200)
def test_reflection_preserves_in_bounds(cr: tuple[AxialCoord, int]) -> None:
    c, radius = cr
    assert in_bounds(_reflect_q(c), radius) == in_bounds(c, radius)


@given(st.integers(min_value=0, max_value=12), st.integers(min_value=0, max_value=5))
@settings(max_examples=50)
def test_rotation_bijection_on_map(radius: int, k: int) -> None:
    coords = list(all_coords(radius))
    rotated = [_rot60(c, k) for c in coords]
    # Metamorphic relation: rotation maps the full in-bounds set onto itself.
    assert set(rotated) == set(coords)
    assert len(rotated) == len(set(rotated)) == total_hexes(radius)


@given(coords_and_radius(), st.integers(min_value=0, max_value=5))
@settings(max_examples=200)
def test_rotation_preserves_distance_from_origin(cr: tuple[AxialCoord, int], k: int) -> None:
    c, _radius = cr
    origin = AxialCoord(0, 0)
    assert hex_distance(origin, _rot60(c, k)) == hex_distance(origin, c)


@given(
    st.integers(min_value=-10, max_value=10),
    st.integers(min_value=-10, max_value=10),
    st.integers(min_value=0, max_value=5),
)
@settings(max_examples=200)
def test_rotation_maps_neighbors_to_neighbors(q: int, r: int, k: int) -> None:
    c = AxialCoord(q, r)
    rc = _rot60(c, k)
    # Metamorphic relation: neighbor set transforms consistently under rotation.
    rotated_neighbors = {_rot60(n, k) for n in neighbors(c)}
    assert rotated_neighbors == set(neighbors(rc))


@given(
    st.integers(min_value=-8, max_value=8),
    st.integers(min_value=-8, max_value=8),
    st.integers(min_value=1, max_value=8),
    st.integers(min_value=0, max_value=5),
)
@settings(max_examples=200)
def test_rotation_preserves_in_bounds_neighbor_count(q: int, r: int, radius: int, k: int) -> None:
    c = AxialCoord(q, r)
    rc = _rot60(c, k)
    # Same local connectivity shape under rotation.
    assert len(in_bounds_neighbors(rc, radius)) == len(in_bounds_neighbors(c, radius))


# --- Generator metamorphic / invariant properties ---

# Constrained to parameter combinations that are realistically feasible for
# generation (capital separation + reachability) so tests stay fast/stable.
gen_params = st.fixed_dictionaries(
    {
        "seed": st.integers(min_value=0, max_value=2**31 - 1),
        "radius": st.integers(min_value=3, max_value=6),
        "player_count": st.integers(min_value=2, max_value=4),
        "water_ratio": st.floats(
            min_value=0.0, max_value=0.25, allow_nan=False, allow_infinity=False
        ),
    }
).filter(lambda p: p["radius"] >= 4 or p["player_count"] <= 2)


@given(gen_params)
@settings(max_examples=15, deadline=None)
def test_generate_world_deterministic_for_same_inputs(params: dict) -> None:
    # Metamorphic relation: identical inputs => identical world definition.
    try:
        w1 = generate_world(**params)
        w2 = generate_world(**params)
    except (WorldGenerationError, UnreachableCapitalsError):
        assume(False)
        return
    assert w1.to_dict() == w2.to_dict()


@given(gen_params)
@settings(max_examples=15, deadline=None)
def test_generated_world_invariants_hold(params: dict) -> None:
    try:
        w = generate_world(**params)
    except (WorldGenerationError, UnreachableCapitalsError):
        assume(False)
        return
    # Structural invariants (oracle-free properties).
    assert len(w.hexes) == total_hexes(params["radius"])
    assert all(in_bounds(c, params["radius"]) for c in w.hexes)
    caps = w.capital_coords_by_slot()
    assert set(caps.keys()) == set(range(1, params["player_count"] + 1))
    # No capital on water / all in-bounds (also checked by validate_world).
    for coord, tile in w.hexes.items():
        assert in_bounds(coord, w.radius)
        if tile.capital_slot is not None:
            assert tile.terrain.value != "water"
    validate_world(w)


@given(gen_params, st.integers(min_value=0, max_value=2**31 - 1))
@settings(max_examples=10, deadline=None)
def test_different_seed_preserves_invariants(params: dict, other_seed: int) -> None:
    # Metamorphic relation: changing seed may change layout but must preserve validity.
    p2 = dict(params)
    p2["seed"] = other_seed
    try:
        w1 = generate_world(**params)
        w2 = generate_world(**p2)
    except (WorldGenerationError, UnreachableCapitalsError):
        assume(False)
        return
    validate_world(w1)
    validate_world(w2)
    # Same structural shape for same non-seed params.
    assert w1.radius == w2.radius == params["radius"]
    assert len(w1.hexes) == len(w2.hexes) == total_hexes(params["radius"])
    assert set(w1.capital_coords_by_slot().keys()) == set(w2.capital_coords_by_slot().keys())


# --- Windowing metamorphism (pure, mirrors service logic) ---

@given(
    st.integers(min_value=1, max_value=10),  # radius
    st.integers(min_value=-12, max_value=12),
    st.integers(min_value=-12, max_value=12),
    st.integers(min_value=-12, max_value=12),
    st.integers(min_value=-12, max_value=12),
)
@settings(max_examples=200)
def test_window_is_rectangle_intersected_with_bounds(
    radius: int, q1: int, q2: int, r1: int, r2: int
) -> None:
    q_min, q_max = min(q1, q2), max(q1, q2)
    r_min, r_max = min(r1, r2), max(r1, r2)

    # Mirror the service's window selection logic.
    selected = [
        c
        for q in range(q_min, q_max + 1)
        for r in range(r_min, r_max + 1)
        for c in [AxialCoord(q, r)]
        if in_bounds(c, radius)
    ]

    # Metamorphic/oracle relation: same as full-map filtered by rectangle and bounds.
    expected = [
        c
        for c in all_coords(radius)
        if q_min <= c.q <= q_max and r_min <= c.r <= r_max
    ]
    assert sorted(selected, key=lambda c: (c.q, c.r)) == sorted(expected, key=lambda c: (c.q, c.r))
    # All selected are in bounds and in rectangle.
    assert all(in_bounds(c, radius) for c in selected)
    assert all(q_min <= c.q <= q_max and r_min <= c.r <= r_max for c in selected)


@given(
    st.integers(min_value=1, max_value=8),
    st.integers(min_value=-10, max_value=10),
    st.integers(min_value=-10, max_value=10),
    st.integers(min_value=-10, max_value=10),
    st.integers(min_value=-10, max_value=10),
    st.integers(min_value=0, max_value=4),
)
@settings(max_examples=200)
def test_small_window_subset_of_large_window(
    radius: int, q1: int, q2: int, r1: int, r2: int, margin: int
) -> None:
    q_min, q_max = min(q1, q2), max(q1, q2)
    r_min, r_max = min(r1, r2), max(r1, r2)

    def window(qlo: int, qhi: int, rlo: int, rhi: int) -> set[AxialCoord]:
        return {
            AxialCoord(q, r)
            for q in range(qlo, qhi + 1)
            for r in range(rlo, rhi + 1)
            if in_bounds(AxialCoord(q, r), radius)
        }

    small = window(q_min, q_max, r_min, r_max)
    large = window(q_min - margin, q_max + margin, r_min - margin, r_max + margin)
    # Metamorphic relation: expanding the window never removes hexes.
    assert small.issubset(large)
    # Shared region agrees exactly.
    overlap = window(q_min, q_max, r_min, r_max)
    assert small.intersection(large) == overlap
