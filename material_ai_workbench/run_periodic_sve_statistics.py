"""CLI for random periodic SVE multi-seed statistical studies."""

from __future__ import annotations

import argparse
from pathlib import Path

from material_ai_workbench.periodic_sve_statistics import (
    SVEStatisticalConfig,
    analyze_sve_statistics,
    create_sve_statistical_study,
    load_sve_statistical_study,
    run_sve_statistical_study,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create, resume and analyze a multi-seed Abaqus statistical "
            "study for random periodic SVEs."
        )
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-sve-dir", type=Path)
    source.add_argument("--study-dir", type=Path)
    parser.add_argument("--mesh-convergence-result", type=Path)
    parser.add_argument(
        "--seeds",
        default="20260726,20260727,20260728,20260729,20260730,20260731",
        help="Comma-separated integer random seeds.",
    )
    parser.add_argument("--cpus", type=int, default=2)
    parser.add_argument("--minimum-samples", type=int, default=5)
    parser.add_argument(
        "--modulus-ci-tolerance-percent",
        type=float,
        default=10.0,
    )
    parser.add_argument("--poisson-ci-tolerance", type=float, default=0.02)
    parser.add_argument("--vf-ci-tolerance", type=float, default=0.01)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--run-next", action="store_true")
    action.add_argument("--run-all", action="store_true")
    action.add_argument("--analyze", action="store_true")
    args = parser.parse_args()

    if args.source_sve_dir is not None:
        if args.mesh_convergence_result is None:
            parser.error("--mesh-convergence-result is required with --source-sve-dir")
        try:
            seeds = tuple(
                int(value.strip()) for value in args.seeds.split(",") if value.strip()
            )
        except ValueError as exc:
            parser.error(f"Invalid --seeds: {exc}")
        study = create_sve_statistical_study(
            SVEStatisticalConfig(
                source_sve_dir=args.source_sve_dir,
                mesh_convergence_result=args.mesh_convergence_result,
                random_seeds=seeds,
                cpus=args.cpus,
                minimum_samples=args.minimum_samples,
                modulus_relative_ci_tolerance_percent=(
                    args.modulus_ci_tolerance_percent
                ),
                poisson_absolute_ci_tolerance=args.poisson_ci_tolerance,
                volume_fraction_absolute_ci_tolerance=args.vf_ci_tolerance,
            )
        )
    else:
        study = load_sve_statistical_study(args.study_dir)

    if args.run_next:
        study = run_sve_statistical_study(
            study.study_dir,
            max_samples=1,
            analyze=False,
        )
    elif args.run_all:
        study = run_sve_statistical_study(study.study_dir, analyze=True)
    elif args.analyze:
        study = analyze_sve_statistics(study.study_dir)

    print(f"Study directory: {study.study_dir}")
    print(f"Progress: {study.completed_count}/{study.total_samples}")
    for sample in study.samples:
        print(
            f"seed {sample['random_seed']}: {sample['status']} "
            "(reused="
            f"{str(sample.get('reused_source_realization', False)).lower()})"
        )
    if study.result:
        print(f"Result: {study.result.get('status')}")
        print(
            "Statistical convergence verified: "
            f"{str(bool(study.result.get('statistical_convergence_verified'))).lower()}"
        )
        print(f"Training dataset: {study.dataset_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
