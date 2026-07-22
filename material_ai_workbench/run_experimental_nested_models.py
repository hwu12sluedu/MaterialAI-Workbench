"""Run leakage-resistant nested CFRP model selection including an MLP."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from material_ai_workbench.experimental_baselines import DEFAULT_DATASET_DIR
from material_ai_workbench.experimental_datasets import TARGET_COLUMNS
from material_ai_workbench.experimental_nested_models import (
    DEFAULT_FAMILIES,
    DEFAULT_OUTPUT_ROOT,
    SEARCH_PROFILES,
    train_cfrp_nested_models,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Prepared CFRP dataset version directory.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=DEFAULT_OUTPUT_ROOT,
        help="Nested experiment output root.",
    )
    parser.add_argument(
        "--target",
        action="append",
        choices=TARGET_COLUMNS,
        dest="targets",
        help="Target to train; repeat for multiple targets. Defaults to all.",
    )
    parser.add_argument(
        "--family",
        action="append",
        choices=DEFAULT_FAMILIES,
        dest="families",
        help="Model family; repeat for multiple families. Defaults to all.",
    )
    parser.add_argument(
        "--search-profile",
        choices=SEARCH_PROFILES,
        default="standard",
    )
    parser.add_argument("--random-state", type=int, default=42)
    parser.add_argument("--interval-coverage", type=float, default=0.90)
    parser.add_argument("--rf-estimators", type=int, default=100)
    parser.add_argument("--mlp-max-iter", type=int, default=1500)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the nested experiment and emit a machine-readable result."""

    args = build_parser().parse_args(argv)
    try:
        result = train_cfrp_nested_models(
            args.dataset_dir,
            output_root=args.output_root,
            targets=args.targets,
            families=args.families or DEFAULT_FAMILIES,
            search_profile=args.search_profile,
            random_state=args.random_state,
            interval_coverage=args.interval_coverage,
            rf_estimators=args.rf_estimators,
            mlp_max_iter=args.mlp_max_iter,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(
            json.dumps(
                {"status": "error", "error": str(exc)},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    print(
        json.dumps(
            {
                "status": "completed_with_warnings",
                "run_dir": str(result.run_dir),
                "summary_json": str(result.summary_json),
                "comparison_csv": str(result.comparison_csv),
                "inner_search_csv": str(result.inner_search_csv),
                "predictions_csv": str(result.predictions_csv),
                "report_md": str(result.report_md),
                "best_families_by_outer_mae": {
                    target: details["best_family_by_outer_mae"]
                    for target, details in result.summary["targets"].items()
                },
                "mlp_results": {
                    target: details["mlp"]
                    for target, details in result.summary["targets"].items()
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
