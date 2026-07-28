"""CLI for the published periodic-RVE external benchmark."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from material_ai_workbench.rve_external_validation import (
    RVEExternalValidationConfig,
    create_rve_external_validation,
    load_rve_external_validation,
    promote_external_validation_to_statistical_study,
    run_rve_external_validation,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run and promote an external periodic-RVE literature benchmark."
    )
    parser.add_argument("--study-dir", type=Path)
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--promote-statistical-study", type=Path)
    parser.add_argument("--mesh", type=int, default=64)
    parser.add_argument("--cpus", type=int, default=2)
    args = parser.parse_args()

    if args.create:
        study = create_rve_external_validation(
            RVEExternalValidationConfig(
                transverse_elements=args.mesh,
                cpus=args.cpus,
            )
        )
    elif args.study_dir:
        study = load_rve_external_validation(args.study_dir)
    else:
        parser.error("--create or --study-dir is required")

    if args.run:
        study = run_rve_external_validation(study.study_dir)
    payload: dict[str, object] = {
        "study_dir": str(study.study_dir),
        "run_dir": str(study.run_dir),
        "result": study.result,
    }
    if args.promote_statistical_study:
        payload["promotion"] = promote_external_validation_to_statistical_study(
            study.study_dir,
            args.promote_statistical_study,
        )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
