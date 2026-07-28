"""Command-line entry point for the quality-gated RVE elastic pilot."""

from __future__ import annotations

import argparse
from pathlib import Path

from material_ai_workbench.rve_pilot import (
    RVEPilotConfig,
    create_rve_elastic_pilot_plan,
    rerun_rve_pilot_plate_validation,
    run_rve_elastic_pilot_plan,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run or resume the 12-sample Pathan-inspired 3D elastic RVE pilot."
        )
    )
    parser.add_argument(
        "--resume",
        type=Path,
        help="Existing pilot directory containing pilot_plan.json.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Root directory for a newly created pilot.",
    )
    parser.add_argument(
        "--max-samples",
        type=int,
        help="Run at most this many pending RVE samples.",
    )
    parser.add_argument(
        "--skip-plate",
        action="store_true",
        help="Skip the final surrogate-vs-RVE Abaqus plate comparison.",
    )
    parser.add_argument(
        "--plate-only",
        action="store_true",
        help="Rerun only the paired plate validation from frozen artifacts.",
    )
    args = parser.parse_args()

    if args.plate_only:
        if not args.resume:
            parser.error("--plate-only requires --resume")
        result = rerun_rve_pilot_plate_validation(args.resume)
        print(f"Pilot directory: {result.run_dir}")
        print(f"Status: {result.result.get('status')}")
        print(f"Report: {result.report_path}")
        return 0

    if args.resume:
        run_dir = args.resume
    else:
        config = RVEPilotConfig()
        if args.output_dir:
            config.output_dir = args.output_dir
        run_dir = create_rve_elastic_pilot_plan(config).run_dir

    result = run_rve_elastic_pilot_plan(
        run_dir,
        max_samples=args.max_samples,
        run_plate_validation=not args.skip_plate,
    )
    print(f"Pilot directory: {result.run_dir}")
    print(f"Status: {result.result.get('status')}")
    print(f"Report: {result.report_path}")
    return 0 if result.result.get("status") in {"completed", "samples_processed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
