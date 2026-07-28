"""CLI for preparing and solving random periodic SVE Abaqus labels."""

from __future__ import annotations

import argparse
from pathlib import Path

from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    prepare_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare six strict-PBC Abaqus jobs from a random periodic SVE "
            "and optionally solve them."
        )
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--source-sve-dir",
        type=Path,
        help="Directory containing periodic_sve_layout.json.",
    )
    source.add_argument(
        "--prepared-run",
        type=Path,
        help="Existing directory containing periodic_sve_abaqus_manifest.json.",
    )
    parser.add_argument("--name", default="elastic_pbc")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--transverse-elements", type=int, default=24)
    parser.add_argument("--extrusion-elements", type=int, default=2)
    parser.add_argument("--strain", type=float, default=0.001)
    parser.add_argument("--fiber-e", type=float, default=230_000.0)
    parser.add_argument("--fiber-nu", type=float, default=0.20)
    parser.add_argument("--matrix-e", type=float, default=3_500.0)
    parser.add_argument("--matrix-nu", type=float, default=0.35)
    parser.add_argument("--cpus", type=int, default=2)
    parser.add_argument(
        "--solve",
        action="store_true",
        help="Submit all six Abaqus jobs and extract ODB labels.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-run a prepared case even if pilot labels already exist.",
    )
    args = parser.parse_args()

    if args.prepared_run is not None:
        if not args.solve:
            parser.error("--prepared-run requires --solve")
        result = solve_periodic_sve_abaqus(
            args.prepared_run,
            force=bool(args.force),
        )
    else:
        config = PeriodicSVEAbaqusConfig(
            source_sve_dir=args.source_sve_dir,
            name=args.name,
            output_dir=args.output_dir,
            transverse_elements=args.transverse_elements,
            extrusion_elements=args.extrusion_elements,
            macro_strain=args.strain,
            fiber_e=args.fiber_e,
            fiber_nu=args.fiber_nu,
            matrix_e=args.matrix_e,
            matrix_nu=args.matrix_nu,
            cpus=args.cpus,
        )
        result = prepare_periodic_sve_abaqus(config)
        if args.solve:
            result = solve_periodic_sve_abaqus(result.run_dir)

    print(f"Run directory: {result.run_dir}")
    print(f"Status: {result.summary.get('status')}")
    print(
        "Abaqus labels available: "
        f"{str(bool(result.summary.get('abaqus_labels_available'))).lower()}"
    )
    properties = result.summary.get("homogenized_properties", {})
    for key in ("E1", "E2", "E3", "G12", "G13", "G23"):
        if key in properties:
            print(f"{key}: {properties[key]:.8g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
