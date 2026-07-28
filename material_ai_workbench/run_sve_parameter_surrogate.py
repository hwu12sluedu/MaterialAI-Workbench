"""CLI for real-FE SVE parameter studies and leakage-safe surrogates."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from material_ai_workbench.sve_parameter_surrogate import (
    SVEParameterStudyConfig,
    analyze_sve_parameter_study,
    create_sve_parameter_study,
    load_sve_parameter_study,
    run_sve_parameter_study,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create, resume and analyze a real-Abaqus SVE parameter study."
    )
    parser.add_argument("--study-dir", type=Path)
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--external-validation-result", type=Path)
    parser.add_argument("--run-next", action="store_true")
    parser.add_argument("--run-all", action="store_true")
    parser.add_argument("--analyze", action="store_true")
    parser.add_argument("--design-points", type=int, default=6)
    parser.add_argument("--realizations", type=int, default=2)
    parser.add_argument("--challenge-realizations", type=int, default=2)
    parser.add_argument("--mesh", type=int, default=48)
    parser.add_argument("--cpus", type=int, default=2)
    args = parser.parse_args()

    if args.create:
        if not args.external_validation_result:
            parser.error("--external-validation-result is required with --create")
        study = create_sve_parameter_study(
            SVEParameterStudyConfig(
                external_validation_result=args.external_validation_result,
                design_point_count=args.design_points,
                realizations_per_point=args.realizations,
                challenge_realizations=args.challenge_realizations,
                transverse_elements=args.mesh,
                cpus=args.cpus,
            )
        )
    elif args.study_dir:
        study = load_sve_parameter_study(args.study_dir)
    else:
        parser.error("--create or --study-dir is required")

    if args.run_next:
        study = run_sve_parameter_study(
            study.study_dir,
            max_samples=1,
            analyze=False,
        )
    if args.run_all:
        study = run_sve_parameter_study(study.study_dir, analyze=True)
    if args.analyze:
        study = analyze_sve_parameter_study(study.study_dir)
    print(
        json.dumps(
            {
                "study_dir": str(study.study_dir),
                "completed_count": study.completed_count,
                "total_samples": study.total_samples,
                "result": study.result,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
