"""CLI for unseen-SVE material-card propagation through a 3D plate."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from material_ai_workbench.sve_plate_propagation import (
    SVEPlatePropagationConfig,
    analyze_sve_plate_propagation,
    create_sve_plate_propagation,
    load_sve_plate_propagation,
    run_sve_plate_propagation,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run paired surrogate/truth 3D plate propagation studies."
    )
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--parameter-study-dir", type=Path)
    parser.add_argument("--run-next", action="store_true")
    parser.add_argument("--run-all", action="store_true")
    parser.add_argument("--analyze", action="store_true")
    parser.add_argument("--mesh-size", type=float, default=2.0)
    parser.add_argument("--cpus", type=int, default=2)
    args = parser.parse_args()

    if args.create:
        if not args.parameter_study_dir:
            parser.error("--parameter-study-dir is required with --create")
        run = create_sve_plate_propagation(
            SVEPlatePropagationConfig(
                parameter_study_dir=args.parameter_study_dir,
                mesh_size=args.mesh_size,
                cpus=args.cpus,
            )
        )
    elif args.run_dir:
        run = load_sve_plate_propagation(args.run_dir)
    else:
        parser.error("--create or --run-dir is required")

    if args.run_next:
        run = run_sve_plate_propagation(
            run.run_dir,
            max_cases=1,
            analyze=False,
        )
    if args.run_all:
        run = run_sve_plate_propagation(run.run_dir, analyze=True)
    if args.analyze:
        run = analyze_sve_plate_propagation(run.run_dir)
    print(
        json.dumps(
            {
                "run_dir": str(run.run_dir),
                "completed_count": run.completed_count,
                "total_cases": run.total_cases,
                "result": run.result,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
