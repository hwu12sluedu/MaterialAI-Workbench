"""CLI for random periodic SVE mesh-convergence studies."""

from __future__ import annotations

import argparse
from pathlib import Path

from material_ai_workbench.periodic_sve_convergence import (
    MeshConvergenceConfig,
    analyze_mesh_convergence,
    create_mesh_convergence_study,
    load_mesh_convergence_study,
    run_mesh_convergence_study,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create, resume and analyze a multi-resolution Abaqus "
            "mesh-convergence study for one random periodic SVE."
        )
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-sve-dir", type=Path)
    source.add_argument("--study-dir", type=Path)
    parser.add_argument(
        "--resolutions",
        default="16,24,32,48",
        help="Comma-separated transverse element counts.",
    )
    parser.add_argument("--cpus", type=int, default=2)
    parser.add_argument("--modulus-tolerance-percent", type=float, default=5.0)
    parser.add_argument("--poisson-tolerance", type=float, default=0.02)
    parser.add_argument("--vf-tolerance", type=float, default=0.01)
    parser.add_argument(
        "--no-reuse",
        action="store_true",
        help="Do not reuse matching quality-gated SVE runs.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--run-next", action="store_true")
    action.add_argument("--run-all", action="store_true")
    action.add_argument("--analyze", action="store_true")
    args = parser.parse_args()

    if args.source_sve_dir is not None:
        try:
            resolutions = tuple(
                int(value.strip())
                for value in args.resolutions.split(",")
                if value.strip()
            )
        except ValueError as exc:
            parser.error(f"Invalid --resolutions: {exc}")
        study = create_mesh_convergence_study(
            MeshConvergenceConfig(
                source_sve_dir=args.source_sve_dir,
                resolutions=resolutions,
                cpus=args.cpus,
                modulus_tolerance_percent=args.modulus_tolerance_percent,
                poisson_absolute_tolerance=args.poisson_tolerance,
                volume_fraction_tolerance=args.vf_tolerance,
                reuse_completed_runs=not args.no_reuse,
            )
        )
    else:
        study = load_mesh_convergence_study(args.study_dir)

    if args.run_next:
        study = run_mesh_convergence_study(
            study.study_dir,
            max_levels=1,
            analyze=False,
        )
    elif args.run_all:
        study = run_mesh_convergence_study(study.study_dir, analyze=True)
    elif args.analyze:
        study = analyze_mesh_convergence(study.study_dir)

    print(f"Study directory: {study.study_dir}")
    print(f"Progress: {study.completed_count}/{study.total_levels}")
    for level in study.levels:
        print(
            f"mesh {level['resolution']}: {level['status']} "
            f"(reused={str(level.get('reused_existing_run', False)).lower()})"
        )
    if study.result:
        print(f"Result: {study.result.get('status')}")
        print(
            "Mesh convergence verified: "
            f"{str(bool(study.result.get('mesh_convergence_verified'))).lower()}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
