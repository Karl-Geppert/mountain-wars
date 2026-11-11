"""CLI for world generation."""

from __future__ import annotations

import argparse
import sys

from mountain_wars.world.definition import save_definition
from mountain_wars.world.generator import generate_world


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mountain-wars-world",
        description="Generate world definition",
    )
    parser.add_argument("--seed", type=int, required=True, help="Deterministic generation seed")
    parser.add_argument(
        "--radius",
        "--size",
        dest="radius",
        type=int,
        required=True,
        help="Map radius R",
    )
    parser.add_argument(
        "--player-count",
        type=int,
        required=True,
        help="Number of player slots (2-4)",
    )
    parser.add_argument(
        "--water-ratio",
        type=float,
        default=0.25,
        help="Approximate water ratio",
    )
    parser.add_argument("--capital-min-sep-ratio", type=float, default=0.25)
    parser.add_argument("--capital-max-sep-ratio", type=float, default=0.75)
    parser.add_argument("--output", "-o", required=True, help="Output JSON file path")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        world = generate_world(
            seed=args.seed,
            radius=args.radius,
            player_count=args.player_count,
            water_ratio=args.water_ratio,
            capital_min_sep_ratio=args.capital_min_sep_ratio,
            capital_max_sep_ratio=args.capital_max_sep_ratio,
        )
        save_definition(world, args.output)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
