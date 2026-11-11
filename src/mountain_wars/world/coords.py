"""Axial hex coordinates, bounds, and adjacency."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True, order=True)
class AxialCoord:
    """Axial hex coordinate (q, r)."""

    q: int
    r: int

    def __iter__(self) -> Iterator[int]:
        yield self.q
        yield self.r

    def to_tuple(self) -> tuple[int, int]:
        return (self.q, self.r)


# Axial neighbor direction vectors in a fixed order.
NEIGHBOR_DIRECTIONS: tuple[AxialCoord, ...] = (
    AxialCoord(1, 0),
    AxialCoord(1, -1),
    AxialCoord(0, -1),
    AxialCoord(-1, 0),
    AxialCoord(-1, 1),
    AxialCoord(0, 1),
)


def hex_distance(a: AxialCoord, b: AxialCoord) -> int:
    """Return hex-grid distance between two axial coordinates."""

    dq = a.q - b.q
    dr = a.r - b.r
    return max(abs(dq), abs(dr), abs(dq + dr))


def in_bounds(coord: AxialCoord, radius: int) -> bool:
    """Return True if coord is inside hexagonal map of given radius R centered at (0,0)."""

    if radius < 0:
        return False
    q, r = coord.q, coord.r
    return max(abs(q), abs(r), abs(q + r)) <= radius


def total_hexes(radius: int) -> int:
    """Return total number of in-bounds hexes for radius R: 3R(R+1)+1."""

    if radius < 0:
        raise ValueError("radius must be >= 0")
    return 3 * radius * (radius + 1) + 1


def require_in_bounds(coord: AxialCoord, radius: int) -> AxialCoord:
    """Validate that a coordinate is in-bounds, else raise ValueError."""

    if not in_bounds(coord, radius):
        raise ValueError(f"coordinate {coord.to_tuple()} is out of bounds for radius {radius}")
    return coord


def neighbors(coord: AxialCoord) -> tuple[AxialCoord, ...]:
    """Return the six axial neighbors of a coordinate (unfiltered)."""

    return tuple(AxialCoord(coord.q + d.q, coord.r + d.r) for d in NEIGHBOR_DIRECTIONS)


def in_bounds_neighbors(coord: AxialCoord, radius: int) -> tuple[AxialCoord, ...]:
    """Return neighbors that fall within map bounds."""

    return tuple(n for n in neighbors(coord) if in_bounds(n, radius))


def all_coords(radius: int) -> Iterator[AxialCoord]:
    """Iterate all in-bounds coordinates for a hexagonal map of radius R."""

    if radius < 0:
        raise ValueError("radius must be >= 0")
    for q in range(-radius, radius + 1):
        r_min = max(-radius, -q - radius)
        r_max = min(radius, -q + radius)
        for r in range(r_min, r_max + 1):
            yield AxialCoord(q, r)


def filter_in_bounds(coords: Iterable[AxialCoord], radius: int) -> list[AxialCoord]:
    """Return only coordinates that are in-bounds."""

    return [c for c in coords if in_bounds(c, radius)]
