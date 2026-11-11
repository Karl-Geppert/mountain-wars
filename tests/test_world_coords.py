"""Tests for axial coordinates, bounds, and adjacency (M1/2.1)."""

import pytest

from mountain_wars.world.coords import (
    NEIGHBOR_DIRECTIONS,
    AxialCoord,
    all_coords,
    filter_in_bounds,
    hex_distance,
    in_bounds,
    in_bounds_neighbors,
    neighbors,
    require_in_bounds,
    total_hexes,
)


def test_six_neighbor_offsets() -> None:
    center = AxialCoord(0, 0)
    assert neighbors(center) == (
        AxialCoord(1, 0),
        AxialCoord(1, -1),
        AxialCoord(0, -1),
        AxialCoord(-1, 0),
        AxialCoord(-1, 1),
        AxialCoord(0, 1),
    )
    assert len(NEIGHBOR_DIRECTIONS) == 6


def test_neighbors_are_coordinate_computable() -> None:
    c = AxialCoord(2, -3)
    ns = neighbors(c)
    assert ns == tuple(AxialCoord(c.q + d.q, c.r + d.r) for d in NEIGHBOR_DIRECTIONS)
    assert len(ns) == 6


def test_in_bounds_predicate_and_total_count() -> None:
    r = 2
    coords = list(all_coords(r))
    assert len(coords) == total_hexes(r) == 19
    assert all(in_bounds(c, r) for c in coords)
    assert in_bounds(AxialCoord(0, 0), r)
    assert in_bounds(AxialCoord(2, 0), r)
    assert in_bounds(AxialCoord(2, -2), r)  # |q+r| == 0
    assert in_bounds(AxialCoord(-1, 2), r)  # q+r == 1


@pytest.mark.parametrize(
    "coord",
    [
        AxialCoord(3, 0),  # |q| > R
        AxialCoord(0, 3),  # |r| > R
        AxialCoord(2, 1),  # |q+r| = 3 > R
        AxialCoord(-2, -1),
    ],
)
def test_out_of_bounds_rejected(coord: AxialCoord) -> None:
    r = 2
    assert not in_bounds(coord, r)
    with pytest.raises(ValueError, match="out of bounds"):
        require_in_bounds(coord, r)


def test_neighbors_filtered_to_bounds() -> None:
    r = 1
    # corner of radius-1 hex has some neighbors out of bounds
    corner = AxialCoord(1, 0)
    ns = in_bounds_neighbors(corner, r)
    assert all(in_bounds(n, r) for n in ns)
    assert len(ns) < 6
    assert AxialCoord(2, 0) not in ns
    assert set(ns) == {AxialCoord(1, -1), AxialCoord(0, 0), AxialCoord(0, 1)}


def test_filter_in_bounds() -> None:
    r = 1
    coords = [AxialCoord(0, 0), AxialCoord(2, 0), AxialCoord(-1, 1), AxialCoord(5, 5)]
    assert filter_in_bounds(coords, r) == [AxialCoord(0, 0), AxialCoord(-1, 1)]


def test_hex_distance() -> None:
    assert hex_distance(AxialCoord(0, 0), AxialCoord(0, 0)) == 0
    assert hex_distance(AxialCoord(0, 0), AxialCoord(1, -1)) == 1
    assert hex_distance(AxialCoord(0, 0), AxialCoord(2, -1)) == 2
    assert hex_distance(AxialCoord(-2, 1), AxialCoord(1, 1)) == 3
