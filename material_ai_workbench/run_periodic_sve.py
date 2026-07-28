"""CLI for generating a random geometrically periodic 2D SVE."""

from __future__ import annotations

import argparse
from pathlib import Path

from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate a random non-overlapping periodic 2D fiber SVE."
    )
    parser.add_argument("--name", default="random_periodic_sve")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--vf", type=float, default=0.30)
    parser.add_argument("--fibers", type=int, default=20)
    parser.add_argument("--raster", type=int, default=128)
    parser.add_argument("--seed", type=int, default=20260726)
    args = parser.parse_args()

    config = PeriodicSVEConfig(
        name=args.name,
        target_vf=args.vf,
        fiber_count=args.fibers,
        raster_size=args.raster,
        random_seed=args.seed,
    )
    if args.output_dir:
        config.output_dir = args.output_dir
    result = generate_periodic_sve(config)
    print(f"SVE directory: {result.run_dir}")
    print(f"Preview: {result.preview_path}")
    print(f"Raster Vf: {result.summary['quality']['raster_vf']:.6f}")
    print("Abaqus labels available: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
