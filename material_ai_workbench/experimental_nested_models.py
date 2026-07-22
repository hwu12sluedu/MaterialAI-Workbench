"""Nested material-group model selection for the governed CFRP dataset."""

from __future__ import annotations

import json
import os
import pickle
import shutil
import warnings
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from uuid import uuid4

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.compose import TransformedTargetRegressor
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR

from material_ai_workbench.config import EXPERIMENTS_ROOT
from material_ai_workbench.experimental_baselines import (
    DEFAULT_DATASET_DIR,
    TARGET_UNITS,
    _artifact_inventory,
    _conformal_half_width,
    _features,
    _normalize_selection,
    _regression_metrics,
    _run_id,
    _runtime_versions,
    _sha256,
    _targets,
    _utc_now,
    _write_csv,
    _write_json,
    _write_text,
    load_cfrp_baseline_dataset,
    validate_target_split_contract,
)
from material_ai_workbench.experimental_datasets import (
    FEATURE_COLUMNS,
    TARGET_COLUMNS,
)

DEFAULT_FAMILIES = ("mean", "ridge", "random_forest", "svr", "mlp")
FAMILY_LABELS = {
    "mean": "Training mean",
    "ridge": "Tuned ridge regression",
    "random_forest": "Tuned random forest",
    "svr": "Tuned support vector regression",
    "mlp": "Tuned neural network (MLP)",
}
SEARCH_PROFILES = ("smoke", "standard")
DEFAULT_OUTPUT_ROOT = EXPERIMENTS_ROOT / "cfrp_nested_models"


@dataclass(frozen=True)
class HyperparameterCandidate:
    """One deterministic candidate in a family-specific search space."""

    candidate_id: str
    family: str
    params: dict[str, Any]


@dataclass(frozen=True)
class NestedModelRun:
    """Artifacts produced by one nested grouped CFRP experiment."""

    run_dir: Path
    manifest_json: Path
    summary_json: Path
    comparison_csv: Path
    fold_metrics_csv: Path
    predictions_csv: Path
    inner_search_csv: Path
    report_md: Path
    figure_paths: tuple[Path, ...]
    model_paths: tuple[Path, ...]
    summary: dict[str, Any]


def train_cfrp_nested_models(
    dataset_dir: Path | str = DEFAULT_DATASET_DIR,
    *,
    output_root: Path | str = DEFAULT_OUTPUT_ROOT,
    targets: Sequence[str] | None = None,
    families: Sequence[str] = DEFAULT_FAMILIES,
    search_profile: str = "standard",
    random_state: int = 42,
    interval_coverage: float = 0.90,
    rf_estimators: int = 100,
    mlp_max_iter: int = 1500,
) -> NestedModelRun:
    """Tune model families without exposing an outer material type.

    Each outer fold holds out one complete material type. Candidate selection
    uses leave-one-material-type-out predictions from the outer training rows
    only. Reported metrics are outer OOF metrics; full-data models are saved for
    inference but never used to calculate those metrics.
    """

    selected_targets = _normalize_selection(
        targets or TARGET_COLUMNS, allowed=TARGET_COLUMNS, label="target"
    )
    selected_families = _normalize_selection(
        families, allowed=DEFAULT_FAMILIES, label="family"
    )
    profile = str(search_profile).strip().lower()
    if profile not in SEARCH_PROFILES:
        raise ValueError(
            f"Unsupported search_profile: {search_profile}. "
            f"Allowed: {', '.join(SEARCH_PROFILES)}"
        )
    if not 0.5 <= float(interval_coverage) < 1.0:
        raise ValueError("interval_coverage must be in [0.5, 1.0).")
    if int(rf_estimators) < 10:
        raise ValueError("rf_estimators must be at least 10.")
    if int(mlp_max_iter) < 100:
        raise ValueError("mlp_max_iter must be at least 100.")

    search_spaces = build_search_spaces(
        profile,
        rf_estimators=int(rf_estimators),
        mlp_max_iter=int(mlp_max_iter),
    )
    bundle = load_cfrp_baseline_dataset(dataset_dir)
    output = Path(output_root).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_id = _run_id()
    final_dir = output / run_id
    working_dir = output / f".{run_id}.{uuid4().hex}.partial"
    working_dir.mkdir(parents=False, exist_ok=False)

    try:
        predictions: list[dict[str, Any]] = []
        fold_metrics: list[dict[str, Any]] = []
        inner_search: list[dict[str, Any]] = []
        comparison: list[dict[str, Any]] = []
        model_paths: list[Path] = []

        for target in selected_targets:
            outer_folds = validate_target_split_contract(bundle, target)
            target_rows = sorted(
                (row for row in bundle.rows_by_id.values() if row[target] is not None),
                key=lambda row: str(row["sample_id"]),
            )
            target_comparison: list[dict[str, Any]] = []

            for family in selected_families:
                candidates = search_spaces[family]
                family_predictions: list[dict[str, Any]] = []
                selected_outer_candidates: list[str] = []
                selected_inner_fit_warning_count = 0
                outer_fit_warning_count = 0

                for outer_fold in outer_folds:
                    train_rows = [
                        bundle.rows_by_id[sample_id]
                        for sample_id in outer_fold["train_sample_ids"]
                    ]
                    test_rows = [
                        bundle.rows_by_id[sample_id]
                        for sample_id in outer_fold["test_sample_ids"]
                    ]
                    selected, search_rows, calibration_rows = _select_candidate(
                        train_rows=train_rows,
                        target=target,
                        family=family,
                        candidates=candidates,
                        scope="outer_fold",
                        outer_fold_id=str(outer_fold["fold_id"]),
                        random_state=random_state,
                    )
                    inner_search.extend(search_rows)
                    selected_outer_candidates.append(selected.candidate_id)
                    selected_search_row = next(
                        row for row in search_rows if row["selected"]
                    )
                    selected_inner_fit_warning_count += int(
                        selected_search_row["fit_warning_count"]
                    )

                    estimator = _make_candidate_estimator(
                        selected, random_state=random_state
                    )
                    fit_warning_count = _fit_with_warning_count(
                        estimator,
                        _features(train_rows),
                        _targets(train_rows, target),
                    )
                    outer_fit_warning_count += fit_warning_count
                    predicted = np.asarray(
                        estimator.predict(_features(test_rows)), dtype=float
                    )
                    calibration_errors = [
                        float(row["absolute_error"]) for row in calibration_rows
                    ]
                    half_width = _conformal_half_width(
                        calibration_errors, coverage=float(interval_coverage)
                    )
                    outer_prediction_rows = _outer_prediction_rows(
                        target=target,
                        family=family,
                        fold=outer_fold,
                        test_rows=test_rows,
                        predicted=predicted,
                        selected=selected,
                        inner_selection_mae=float(selected_search_row["inner_mae"]),
                        interval_half_width=float(half_width),
                        calibration_sample_count=len(calibration_errors),
                        fit_warning_count=fit_warning_count,
                    )
                    predictions.extend(outer_prediction_rows)
                    family_predictions.extend(outer_prediction_rows)

                    fold_summary = _regression_metrics(outer_prediction_rows)
                    fold_summary.update(
                        {
                            "target": target,
                            "target_unit": TARGET_UNITS.get(target),
                            "family": family,
                            "family_label": FAMILY_LABELS[family],
                            "fold_id": str(outer_fold["fold_id"]),
                            "test_group": int(outer_fold["test_group"]),
                            "test_group_name": str(
                                outer_fold.get("test_group_name", "")
                            ),
                            "train_count": len(train_rows),
                            "test_count": len(test_rows),
                            "inner_group_count": len(
                                {int(row["material_type_id"]) for row in train_rows}
                            ),
                            "candidate_count": len(candidates),
                            "selected_candidate_id": selected.candidate_id,
                            "selected_params_json": _params_json(selected.params),
                            "inner_selection_mae": float(
                                selected_search_row["inner_mae"]
                            ),
                            "inner_selection_fit_warning_count": int(
                                selected_search_row["fit_warning_count"]
                            ),
                            "calibration_sample_count": len(calibration_errors),
                            "interval_half_width": float(half_width),
                            "fit_warning_count": fit_warning_count,
                        }
                    )
                    fold_metrics.append(fold_summary)

                family_metrics = _regression_metrics(family_predictions)
                selection_counts = Counter(selected_outer_candidates)
                most_selected_candidate, most_selected_count = sorted(
                    selection_counts.items(), key=lambda item: (-item[1], item[0])
                )[0]

                full_selected, full_search_rows, full_calibration_rows = (
                    _select_candidate(
                        train_rows=target_rows,
                        target=target,
                        family=family,
                        candidates=candidates,
                        scope="full_data",
                        outer_fold_id="full_data_selection",
                        random_state=random_state,
                    )
                )
                inner_search.extend(full_search_rows)
                full_selected_search_row = next(
                    row for row in full_search_rows if row["selected"]
                )
                full_estimator = _make_candidate_estimator(
                    full_selected, random_state=random_state
                )
                full_fit_warning_count = _fit_with_warning_count(
                    full_estimator,
                    _features(target_rows),
                    _targets(target_rows, target),
                )
                full_interval_half_width = _conformal_half_width(
                    [float(row["absolute_error"]) for row in full_calibration_rows],
                    coverage=float(interval_coverage),
                )

                family_metrics.update(
                    {
                        "target": target,
                        "target_unit": TARGET_UNITS.get(target),
                        "family": family,
                        "family_label": FAMILY_LABELS[family],
                        "sample_count": len(family_predictions),
                        "group_count": len(outer_folds),
                        "candidate_count": len(candidates),
                        "selected_candidate_unique_count": len(selection_counts),
                        "most_selected_candidate_id": most_selected_candidate,
                        "most_selected_candidate_count": most_selected_count,
                        "outer_selected_candidates_json": json.dumps(
                            dict(sorted(selection_counts.items())),
                            ensure_ascii=True,
                            sort_keys=True,
                        ),
                        "full_data_candidate_id": full_selected.candidate_id,
                        "full_data_params_json": _params_json(full_selected.params),
                        "full_data_inner_mae": float(
                            full_selected_search_row["inner_mae"]
                        ),
                        "selected_inner_fit_warning_count": (
                            selected_inner_fit_warning_count
                        ),
                        "outer_fit_warning_count": outer_fit_warning_count,
                        "full_data_inner_fit_warning_count": int(
                            full_selected_search_row["fit_warning_count"]
                        ),
                        "full_data_interval_half_width": float(
                            full_interval_half_width
                        ),
                        "full_data_fit_warning_count": full_fit_warning_count,
                        "evaluation_strategy": "nested_leave_one_material_type_out",
                        "selection_metric": "pooled_inner_oof_mae",
                        "interval_method": (
                            "selected_candidate_inner_group_oof_absolute_residual_conformal"
                        ),
                        "interval_nominal_coverage": float(interval_coverage),
                    }
                )
                family_metrics["interval_coverage_gap"] = (
                    float(family_metrics["interval_empirical_coverage"])
                    - float(interval_coverage)
                    if family_metrics["interval_empirical_coverage"] is not None
                    else None
                )
                target_comparison.append(family_metrics)

                model_path = _save_full_model(
                    working_dir=working_dir,
                    estimator=full_estimator,
                    target=target,
                    family=family,
                    selected=full_selected,
                    oof_metrics=family_metrics,
                    sample_count=len(target_rows),
                    group_count=len(outer_folds),
                    interval_half_width=float(full_interval_half_width),
                    interval_coverage=float(interval_coverage),
                    fit_warning_count=full_fit_warning_count,
                    bundle=bundle,
                    search_profile=profile,
                    random_state=random_state,
                )
                model_paths.append(model_path)

            _rank_families(target_comparison)
            comparison.extend(target_comparison)

        predictions.sort(
            key=lambda row: (
                str(row["target"]),
                _family_order(str(row["family"])),
                str(row["sample_id"]),
            )
        )
        fold_metrics.sort(
            key=lambda row: (
                str(row["target"]),
                _family_order(str(row["family"])),
                str(row["fold_id"]),
            )
        )
        inner_search.sort(
            key=lambda row: (
                str(row["target"]),
                _family_order(str(row["family"])),
                0 if row["scope"] == "outer_fold" else 1,
                str(row["outer_fold_id"]),
                int(row["rank_by_inner_mae"]),
            )
        )
        comparison.sort(key=lambda row: (str(row["target"]), int(row["rank_by_mae"])))

        predictions_csv = working_dir / "predictions.csv"
        fold_metrics_csv = working_dir / "fold_metrics.csv"
        inner_search_csv = working_dir / "inner_search.csv"
        comparison_csv = working_dir / "model_comparison.csv"
        _write_csv(predictions_csv, predictions, _prediction_columns())
        _write_csv(fold_metrics_csv, fold_metrics, _fold_metric_columns())
        _write_csv(inner_search_csv, inner_search, _inner_search_columns())
        _write_csv(comparison_csv, comparison, _comparison_columns())

        figure_paths = _write_figures(
            working_dir / "figures",
            predictions,
            comparison,
            selected_targets,
            selected_families,
        )
        summary = _build_summary(
            run_id=run_id,
            bundle=bundle,
            comparison=comparison,
            targets=selected_targets,
            families=selected_families,
            search_profile=profile,
            search_spaces=search_spaces,
            random_state=random_state,
            interval_coverage=float(interval_coverage),
            rf_estimators=int(rf_estimators),
            mlp_max_iter=int(mlp_max_iter),
        )
        summary_json = working_dir / "summary.json"
        report_md = working_dir / "REPORT_CN.md"
        _write_json(summary_json, summary)
        _write_text(report_md, _render_report(summary, comparison))

        manifest_json = working_dir / "run_manifest.json"
        manifest = {
            "schema_version": 1,
            "run_id": run_id,
            "created_at": _utc_now(),
            "experiment": "cfrp_nested_group_model_selection",
            "source_dataset": {
                "dataset_id": bundle.dataset_manifest["dataset_id"],
                "dataset_version": bundle.dataset_manifest["dataset_version"],
                "dataset_doi": bundle.dataset_manifest["source"]["dataset_doi"],
                "normalized_csv_sha256": bundle.normalized_sha256,
                "grouped_splits_sha256": bundle.split_sha256,
            },
            "configuration": {
                "features": list(FEATURE_COLUMNS),
                "targets": list(selected_targets),
                "families": list(selected_families),
                "search_profile": profile,
                "candidate_counts": {
                    family: len(search_spaces[family]) for family in selected_families
                },
                "random_state": int(random_state),
                "interval_coverage": float(interval_coverage),
                "rf_estimators": int(rf_estimators),
                "mlp_max_iter": int(mlp_max_iter),
            },
            "evaluation": {
                "outer_split": "leave_one_material_type_out",
                "inner_split": "leave_one_material_type_out_on_outer_training_only",
                "selection_metric": "pooled_inner_oof_mae",
                "outer_test_used_for_selection": False,
                "paper_metric_comparability": "not_directly_comparable",
            },
            "runtime": _runtime_versions(),
            "artifacts": _artifact_inventory(working_dir, exclude={manifest_json}),
            "limitations": list(summary["limitations"]),
        }
        _write_json(manifest_json, manifest)
        os.replace(working_dir, final_dir)
    except Exception:
        if working_dir.exists() and working_dir.parent == output:
            shutil.rmtree(working_dir, ignore_errors=True)
        raise

    return NestedModelRun(
        run_dir=final_dir,
        manifest_json=final_dir / "run_manifest.json",
        summary_json=final_dir / "summary.json",
        comparison_csv=final_dir / "model_comparison.csv",
        fold_metrics_csv=final_dir / "fold_metrics.csv",
        predictions_csv=final_dir / "predictions.csv",
        inner_search_csv=final_dir / "inner_search.csv",
        report_md=final_dir / "REPORT_CN.md",
        figure_paths=tuple(
            final_dir / path.relative_to(working_dir) for path in figure_paths
        ),
        model_paths=tuple(
            final_dir / path.relative_to(working_dir) for path in model_paths
        ),
        summary=summary,
    )


def build_search_spaces(
    profile: str, *, rf_estimators: int, mlp_max_iter: int
) -> dict[str, tuple[HyperparameterCandidate, ...]]:
    """Build deterministic candidate grids for production or smoke runs."""

    normalized = str(profile).strip().lower()
    if normalized not in SEARCH_PROFILES:
        raise ValueError(f"Unsupported search profile: {profile}")
    if normalized == "smoke":
        raw_spaces: dict[str, list[dict[str, Any]]] = {
            "mean": [{}],
            "ridge": [{"alpha": 0.1}, {"alpha": 10.0}],
            "random_forest": [
                {
                    "n_estimators": rf_estimators,
                    "max_depth": None,
                    "min_samples_leaf": 1,
                    "max_features": 1.0,
                },
                {
                    "n_estimators": rf_estimators,
                    "max_depth": 4,
                    "min_samples_leaf": 2,
                    "max_features": 1.0,
                },
            ],
            "svr": [
                {"C": 1.0, "epsilon": 0.05, "gamma": "scale"},
                {"C": 10.0, "epsilon": 0.05, "gamma": "scale"},
            ],
            "mlp": [
                {
                    "hidden_layer_sizes": [4],
                    "activation": "tanh",
                    "alpha": 0.01,
                    "max_iter": mlp_max_iter,
                },
                {
                    "hidden_layer_sizes": [8],
                    "activation": "relu",
                    "alpha": 0.1,
                    "max_iter": mlp_max_iter,
                },
            ],
        }
    else:
        raw_spaces = {
            "mean": [{}],
            "ridge": [{"alpha": value} for value in (0.01, 0.1, 1.0, 10.0, 100.0)],
            "random_forest": [
                {
                    "n_estimators": rf_estimators,
                    "max_depth": depth,
                    "min_samples_leaf": leaf,
                    "max_features": 1.0,
                }
                for depth in (None, 4)
                for leaf in (1, 2)
            ],
            "svr": [
                {"C": c_value, "epsilon": 0.05, "gamma": gamma}
                for c_value in (1.0, 10.0, 100.0)
                for gamma in ("scale", 0.1)
            ],
            "mlp": [
                {
                    "hidden_layer_sizes": hidden,
                    "activation": activation,
                    "alpha": alpha,
                    "max_iter": mlp_max_iter,
                }
                for hidden, activation, alpha in (
                    ([4], "tanh", 0.01),
                    ([8], "tanh", 0.01),
                    ([16], "tanh", 0.01),
                    ([16, 8], "tanh", 0.01),
                    ([8], "tanh", 0.1),
                    ([16], "tanh", 0.1),
                    ([8], "relu", 0.1),
                    ([16], "relu", 0.1),
                )
            ],
        }

    return {
        family: tuple(
            HyperparameterCandidate(
                candidate_id=f"{family}_{index:02d}",
                family=family,
                params=dict(params),
            )
            for index, params in enumerate(raw_spaces[family], start=1)
        )
        for family in DEFAULT_FAMILIES
    }


def _select_candidate(
    *,
    train_rows: Sequence[dict[str, Any]],
    target: str,
    family: str,
    candidates: Sequence[HyperparameterCandidate],
    scope: str,
    outer_fold_id: str,
    random_state: int,
) -> tuple[HyperparameterCandidate, list[dict[str, Any]], list[dict[str, Any]]]:
    groups = sorted({int(row["material_type_id"]) for row in train_rows})
    if len(groups) < 2:
        raise ValueError(
            f"Nested selection for {target}/{family} requires at least two groups."
        )

    evaluated: list[
        tuple[HyperparameterCandidate, dict[str, Any], list[dict[str, Any]]]
    ] = []
    for candidate in candidates:
        candidate_predictions: list[dict[str, Any]] = []
        warning_count = 0
        for validation_group in groups:
            inner_train = [
                row
                for row in train_rows
                if int(row["material_type_id"]) != validation_group
            ]
            inner_test = [
                row
                for row in train_rows
                if int(row["material_type_id"]) == validation_group
            ]
            if not inner_train or not inner_test:
                raise ValueError("An inner grouped fold is empty.")
            estimator = _make_candidate_estimator(candidate, random_state=random_state)
            warning_count += _fit_with_warning_count(
                estimator,
                _features(inner_train),
                _targets(inner_train, target),
            )
            predicted = np.asarray(
                estimator.predict(_features(inner_test)), dtype=float
            )
            for row, prediction in zip(inner_test, predicted):
                truth = float(row[target])
                residual = float(prediction - truth)
                candidate_predictions.append(
                    {
                        "sample_id": str(row["sample_id"]),
                        "truth": truth,
                        "prediction": float(prediction),
                        "residual": residual,
                        "absolute_error": abs(residual),
                    }
                )
        metrics = _regression_metrics(candidate_predictions)
        record = {
            "target": target,
            "target_unit": TARGET_UNITS.get(target),
            "family": family,
            "family_label": FAMILY_LABELS[family],
            "scope": scope,
            "outer_fold_id": outer_fold_id,
            "candidate_id": candidate.candidate_id,
            "params_json": _params_json(candidate.params),
            "inner_sample_count": len(candidate_predictions),
            "inner_group_count": len(groups),
            "inner_mae": metrics["mae"],
            "inner_rmse": metrics["rmse"],
            "inner_r2": metrics["r2"],
            "inner_median_absolute_error": metrics["median_absolute_error"],
            "inner_bias": metrics["bias"],
            "fit_warning_count": warning_count,
        }
        evaluated.append((candidate, record, candidate_predictions))

    ordered = sorted(
        evaluated,
        key=lambda item: (
            float(item[1]["inner_mae"]),
            int(item[1]["fit_warning_count"]),
            float(item[1]["inner_rmse"]),
            item[0].candidate_id,
        ),
    )
    for rank, (_, record, _) in enumerate(ordered, start=1):
        record["rank_by_inner_mae"] = rank
        record["selected"] = rank == 1
    selected, _, calibration_rows = ordered[0]
    return selected, [item[1] for item in ordered], calibration_rows


def _make_candidate_estimator(
    candidate: HyperparameterCandidate, *, random_state: int
) -> Any:
    family = candidate.family
    params = candidate.params
    if family == "mean":
        return DummyRegressor(strategy="mean")
    if family == "ridge":
        return Pipeline(
            [
                ("scale", StandardScaler()),
                ("ridge", Ridge(alpha=float(params["alpha"]))),
            ]
        )
    if family == "random_forest":
        return RandomForestRegressor(
            n_estimators=int(params["n_estimators"]),
            max_depth=(
                None if params["max_depth"] is None else int(params["max_depth"])
            ),
            min_samples_leaf=int(params["min_samples_leaf"]),
            max_features=float(params["max_features"]),
            random_state=random_state,
            n_jobs=1,
        )
    if family == "svr":
        return TransformedTargetRegressor(
            regressor=Pipeline(
                [
                    ("scale", StandardScaler()),
                    (
                        "svr",
                        SVR(
                            kernel="rbf",
                            C=float(params["C"]),
                            epsilon=float(params["epsilon"]),
                            gamma=params["gamma"],
                        ),
                    ),
                ]
            ),
            transformer=StandardScaler(),
        )
    if family == "mlp":
        return TransformedTargetRegressor(
            regressor=Pipeline(
                [
                    ("scale", StandardScaler()),
                    (
                        "mlp",
                        MLPRegressor(
                            hidden_layer_sizes=tuple(
                                int(value) for value in params["hidden_layer_sizes"]
                            ),
                            activation=str(params["activation"]),
                            solver="lbfgs",
                            alpha=float(params["alpha"]),
                            max_iter=int(params["max_iter"]),
                            max_fun=30000,
                            random_state=random_state,
                        ),
                    ),
                ]
            ),
            transformer=StandardScaler(),
        )
    raise ValueError(f"Unsupported family: {family}")


def _fit_with_warning_count(estimator: Any, x: np.ndarray, y: np.ndarray) -> int:
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always", ConvergenceWarning)
        estimator.fit(x, y)
    return sum(
        1 for warning in captured if issubclass(warning.category, ConvergenceWarning)
    )


def _outer_prediction_rows(
    *,
    target: str,
    family: str,
    fold: dict[str, Any],
    test_rows: Sequence[dict[str, Any]],
    predicted: np.ndarray,
    selected: HyperparameterCandidate,
    inner_selection_mae: float,
    interval_half_width: float,
    calibration_sample_count: int,
    fit_warning_count: int,
) -> list[dict[str, Any]]:
    rows = []
    for row, prediction in zip(test_rows, predicted):
        truth = float(row[target])
        residual = float(prediction - truth)
        lower = float(prediction - interval_half_width)
        upper = float(prediction + interval_half_width)
        rows.append(
            {
                "target": target,
                "target_unit": TARGET_UNITS.get(target),
                "family": family,
                "family_label": FAMILY_LABELS[family],
                "fold_id": str(fold["fold_id"]),
                "test_group": int(fold["test_group"]),
                "test_group_name": str(fold.get("test_group_name", "")),
                "sample_id": str(row["sample_id"]),
                "source_row": int(row["source_row"]),
                "truth": truth,
                "prediction": float(prediction),
                "residual": residual,
                "absolute_error": abs(residual),
                "relative_error": (
                    abs(residual) / abs(truth) if abs(truth) > 1e-12 else None
                ),
                "prediction_lower": lower,
                "prediction_upper": upper,
                "interval_half_width": float(interval_half_width),
                "interval_covered": bool(lower <= truth <= upper),
                "calibration_sample_count": calibration_sample_count,
                "selected_candidate_id": selected.candidate_id,
                "selected_params_json": _params_json(selected.params),
                "inner_selection_mae": float(inner_selection_mae),
                "fit_warning_count": fit_warning_count,
            }
        )
    return rows


def _rank_families(rows: list[dict[str, Any]]) -> None:
    ordered = sorted(
        rows, key=lambda row: (float(row["mae"]), _family_order(str(row["family"])))
    )
    mean_row = next((row for row in rows if row["family"] == "mean"), None)
    mean_mae = float(mean_row["mae"]) if mean_row is not None else None
    for rank, row in enumerate(ordered, start=1):
        row["rank_by_mae"] = rank
        row["mae_improvement_vs_mean_pct"] = (
            100.0 * (mean_mae - float(row["mae"])) / mean_mae
            if mean_mae is not None and mean_mae > 1e-15
            else None
        )
        row["beats_mean_baseline"] = (
            bool(float(row["mae"]) < mean_mae - 1e-12) if mean_mae is not None else None
        )


def _save_full_model(
    *,
    working_dir: Path,
    estimator: Any,
    target: str,
    family: str,
    selected: HyperparameterCandidate,
    oof_metrics: dict[str, Any],
    sample_count: int,
    group_count: int,
    interval_half_width: float,
    interval_coverage: float,
    fit_warning_count: int,
    bundle: Any,
    search_profile: str,
    random_state: int,
) -> Path:
    model_dir = working_dir / "models" / target
    card_dir = working_dir / "model_cards" / target
    model_dir.mkdir(parents=True, exist_ok=True)
    card_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / f"{family}.pkl"
    payload = {
        "schema_version": 1,
        "estimator": estimator,
        "feature_columns": list(FEATURE_COLUMNS),
        "target": target,
        "target_unit": TARGET_UNITS.get(target),
        "family": family,
        "candidate_id": selected.candidate_id,
        "params": _jsonable(selected.params),
        "prediction_interval_half_width": interval_half_width,
        "prediction_interval_nominal_coverage": interval_coverage,
        "training_sample_count": sample_count,
        "training_group_count": group_count,
        "normalized_csv_sha256": bundle.normalized_sha256,
        "grouped_splits_sha256": bundle.split_sha256,
    }
    with model_path.open("wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)

    _write_json(
        card_dir / f"{family}.json",
        {
            "schema_version": 1,
            "family": family,
            "family_label": FAMILY_LABELS[family],
            "target": target,
            "target_unit": TARGET_UNITS.get(target),
            "feature_columns": list(FEATURE_COLUMNS),
            "selected_candidate_id": selected.candidate_id,
            "selected_params": _jsonable(selected.params),
            "search_profile": search_profile,
            "selection_strategy": "full-data leave-one-material-type-out",
            "outer_evaluation_strategy": "nested leave-one-material-type-out",
            "outer_oof_mae": oof_metrics["mae"],
            "outer_oof_rmse": oof_metrics["rmse"],
            "outer_oof_r2": oof_metrics["r2"],
            "selected_inner_fit_warning_count": oof_metrics[
                "selected_inner_fit_warning_count"
            ],
            "outer_fit_warning_count": oof_metrics["outer_fit_warning_count"],
            "full_data_inner_fit_warning_count": oof_metrics[
                "full_data_inner_fit_warning_count"
            ],
            "prediction_interval_half_width": interval_half_width,
            "prediction_interval_nominal_coverage": interval_coverage,
            "fit_warning_count": fit_warning_count,
            "training_sample_count": sample_count,
            "training_group_count": group_count,
            "random_state": random_state,
            "normalized_csv_sha256": bundle.normalized_sha256,
            "grouped_splits_sha256": bundle.split_sha256,
            "pickle_sha256": _sha256(model_path),
            "security": "Load this pickle only from a trusted local run.",
            "intended_use": (
                "Educational CFRP scalar-property screening with uncertainty; "
                "not design allowables or a constitutive law."
            ),
        },
    )
    return model_path


def _build_summary(
    *,
    run_id: str,
    bundle: Any,
    comparison: Sequence[dict[str, Any]],
    targets: Sequence[str],
    families: Sequence[str],
    search_profile: str,
    search_spaces: dict[str, tuple[HyperparameterCandidate, ...]],
    random_state: int,
    interval_coverage: float,
    rf_estimators: int,
    mlp_max_iter: int,
) -> dict[str, Any]:
    target_summaries: dict[str, Any] = {}
    for target in targets:
        rows = sorted(
            [row for row in comparison if row["target"] == target],
            key=lambda row: int(row["rank_by_mae"]),
        )
        best = rows[0]
        mlp_row = next((row for row in rows if row["family"] == "mlp"), None)
        classical = [
            row for row in rows if row["family"] in {"ridge", "random_forest", "svr"}
        ]
        best_classical = (
            min(classical, key=lambda row: float(row["mae"])) if classical else None
        )
        target_summaries[target] = {
            "target_unit": TARGET_UNITS.get(target),
            "available_sample_count": int(best["sample_count"]),
            "group_count": int(best["group_count"]),
            "best_family_by_outer_mae": best["family"],
            "best_outer_mae": best["mae"],
            "best_outer_rmse": best["rmse"],
            "best_outer_r2": best["r2"],
            "mlp": (
                {
                    "rank_by_mae": mlp_row["rank_by_mae"],
                    "mae": mlp_row["mae"],
                    "rmse": mlp_row["rmse"],
                    "r2": mlp_row["r2"],
                    "beats_mean_baseline": mlp_row["beats_mean_baseline"],
                    "full_data_candidate_id": mlp_row["full_data_candidate_id"],
                    "full_data_params": json.loads(mlp_row["full_data_params_json"]),
                    "beats_best_classical": (
                        bool(float(mlp_row["mae"]) < float(best_classical["mae"]))
                        if best_classical is not None
                        else None
                    ),
                    "mae_change_vs_best_classical_pct": (
                        100.0
                        * (float(mlp_row["mae"]) - float(best_classical["mae"]))
                        / float(best_classical["mae"])
                        if best_classical is not None
                        and float(best_classical["mae"]) > 1e-15
                        else None
                    ),
                    "selected_inner_fit_warning_count": int(
                        mlp_row["selected_inner_fit_warning_count"]
                    ),
                    "outer_fit_warning_count": int(mlp_row["outer_fit_warning_count"]),
                    "full_data_inner_fit_warning_count": int(
                        mlp_row["full_data_inner_fit_warning_count"]
                    ),
                    "full_data_fit_warning_count": int(
                        mlp_row["full_data_fit_warning_count"]
                    ),
                }
                if mlp_row is not None
                else None
            ),
            "best_classical": (
                {
                    "family": best_classical["family"],
                    "mae": best_classical["mae"],
                    "r2": best_classical["r2"],
                }
                if best_classical is not None
                else None
            ),
        }

    return {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": _utc_now(),
        "experiment": "cfrp_nested_group_model_selection",
        "source_dataset": {
            "dataset_id": bundle.dataset_manifest["dataset_id"],
            "dataset_version": bundle.dataset_manifest["dataset_version"],
            "dataset_doi": bundle.dataset_manifest["source"]["dataset_doi"],
            "normalized_csv_sha256": bundle.normalized_sha256,
            "grouped_splits_sha256": bundle.split_sha256,
        },
        "configuration": {
            "features": list(FEATURE_COLUMNS),
            "targets": list(targets),
            "families": list(families),
            "search_profile": search_profile,
            "candidate_counts": {
                family: len(search_spaces[family]) for family in families
            },
            "random_state": random_state,
            "interval_coverage": interval_coverage,
            "rf_estimators": rf_estimators,
            "mlp_max_iter": mlp_max_iter,
        },
        "evaluation": {
            "outer_split": "leave_one_material_type_out",
            "inner_split": "leave_one_material_type_out_on_outer_training_only",
            "selection_metric": "pooled_inner_oof_mae",
            "outer_test_used_for_selection": False,
            "reported_metrics": "outer_oof_only",
        },
        "targets": target_summaries,
        "limitations": [
            "源数据只有 62 行和 9 种材料类型。",
            "嵌套选择可减少数据泄漏，但不能消除小样本不确定性。",
            "这里的 MLP 是表格型标量性能回归器，不是神经网络本构模型。",
            "外层 OOF 指标只估计本数据范围内对未见材料类型的迁移能力。",
            "测试折、Abaqus 结果和论文成绩均未作为隐藏调参目标。",
            "源文件标注的单位被原样保留，没有静默修正。",
            "收敛警告会进入证据表和模型卡；带警告的模型不能直接进入工程部署。",
        ],
    }


def _write_figures(
    figure_dir: Path,
    predictions: Sequence[dict[str, Any]],
    comparison: Sequence[dict[str, Any]],
    targets: Sequence[str],
    families: Sequence[str],
) -> list[Path]:
    figure_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for target in targets:
        prediction_path = figure_dir / f"{target}_nested_prediction_vs_truth.png"
        comparison_path = figure_dir / f"{target}_nested_model_comparison.png"
        _plot_prediction_grid(
            prediction_path,
            target,
            [row for row in predictions if row["target"] == target],
            families,
        )
        _plot_model_comparison(
            comparison_path,
            target,
            [row for row in comparison if row["target"] == target],
        )
        paths.extend([prediction_path, comparison_path])
    return paths


def _plot_prediction_grid(
    path: Path,
    target: str,
    rows: Sequence[dict[str, Any]],
    families: Sequence[str],
) -> None:
    columns = min(3, max(1, len(families)))
    row_count = int(np.ceil(len(families) / columns))
    fig, raw_axes = plt.subplots(
        row_count, columns, figsize=(5.1 * columns, 4.3 * row_count), squeeze=False
    )
    axes = list(raw_axes.flat)
    all_groups = sorted({int(row["test_group"]) for row in rows})
    scatter = None
    for axis, family in zip(axes, families):
        selected = [row for row in rows if row["family"] == family]
        truth = np.asarray([row["truth"] for row in selected], dtype=float)
        prediction = np.asarray([row["prediction"] for row in selected], dtype=float)
        groups = np.asarray([row["test_group"] for row in selected], dtype=float)
        yerr = np.asarray([row["interval_half_width"] for row in selected], dtype=float)
        axis.errorbar(
            truth,
            prediction,
            yerr=yerr,
            fmt="none",
            ecolor="#9ca3af",
            alpha=0.24,
            linewidth=0.8,
        )
        scatter = axis.scatter(
            truth,
            prediction,
            c=groups,
            cmap="tab10",
            s=28,
            edgecolors="white",
            linewidths=0.3,
        )
        lower = float(min(np.min(truth), np.min(prediction)))
        upper = float(max(np.max(truth), np.max(prediction)))
        padding = max((upper - lower) * 0.04, 1e-6)
        axis.plot(
            [lower - padding, upper + padding],
            [lower - padding, upper + padding],
            color="#111827",
            linestyle="--",
            linewidth=1.0,
        )
        metrics = _regression_metrics(selected)
        axis.set_title(
            f"{FAMILY_LABELS[family]}\nMAE={metrics['mae']:.3g}, "
            f"R2={_format_number(metrics['r2'])}"
        )
        axis.set_xlabel("Measured")
        axis.set_ylabel("Nested outer OOF prediction")
        axis.grid(True, alpha=0.2)
    for axis in axes[len(families) :]:
        axis.set_visible(False)
    fig.suptitle(f"Nested material-group validation: {target}")
    fig.subplots_adjust(
        left=0.07,
        right=0.89,
        bottom=0.08,
        top=0.88,
        wspace=0.28,
        hspace=0.36,
    )
    if scatter is not None:
        color_axis = fig.add_axes([0.92, 0.16, 0.015, 0.68])
        colorbar = fig.colorbar(scatter, cax=color_axis, ticks=all_groups)
        colorbar.set_label("Held-out material type")
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_model_comparison(
    path: Path, target: str, rows: Sequence[dict[str, Any]]
) -> None:
    ordered = sorted(rows, key=lambda row: int(row["rank_by_mae"]))
    labels = [str(row["family"]) for row in ordered]
    colors = ["#4c78a8", "#f58518", "#54a24b", "#e45756", "#72b7b2"]
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.6))
    x = np.arange(len(ordered))
    axes[0].bar(x, [float(row["mae"]) for row in ordered], color=colors[: len(x)])
    axes[1].bar(
        x,
        [float(row["r2"]) if row["r2"] is not None else np.nan for row in ordered],
        color=colors[: len(x)],
    )
    axes[0].set_title("Outer OOF mean absolute error")
    axes[0].set_ylabel(f"MAE ({TARGET_UNITS.get(target) or 'source unit'})")
    axes[1].set_title("Outer OOF coefficient of determination")
    axes[1].set_ylabel("R2")
    axes[1].axhline(0.0, color="#111827", linewidth=0.8)
    for axis in axes:
        axis.set_xticks(x, labels, rotation=25, ha="right")
        axis.grid(axis="y", alpha=0.2)
    fig.suptitle(f"Nested model comparison: {target}")
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _render_report(
    summary: dict[str, Any], comparison: Sequence[dict[str, Any]]
) -> str:
    sections = []
    for target, details in summary["targets"].items():
        rows = sorted(
            [row for row in comparison if row["target"] == target],
            key=lambda row: int(row["rank_by_mae"]),
        )
        table = [
            "| 排名 | 模型族 | 外层 MAE | 外层 RMSE | 外层 R2 | 相对 Mean 改善 | 区间覆盖率 | 全数据选中参数 |",
            "|---:|---|---:|---:|---:|---:|---:|---|",
        ]
        for row in rows:
            table.append(
                "| {rank} | `{family}` | {mae} | {rmse} | {r2} | {improvement} | {coverage} | `{params}` |".format(
                    rank=row["rank_by_mae"],
                    family=row["family"],
                    mae=_format_number(row["mae"]),
                    rmse=_format_number(row["rmse"]),
                    r2=_format_number(row["r2"]),
                    improvement=_format_percent(row["mae_improvement_vs_mean_pct"]),
                    coverage=_format_ratio(row["interval_empirical_coverage"]),
                    params=row["full_data_params_json"],
                )
            )
        mlp = details["mlp"]
        mlp_text = (
            f"MLP 的 MAE 排名为 `{mlp['rank_by_mae']}`；"
            f"相对最佳传统模型的 MAE 变化为 "
            f"`{_format_percent(mlp['mae_change_vs_best_classical_pct'])}`。"
            f"收敛警告计数（选中内层拟合/外层重训/全数据内层拟合/"
            f"全数据重训）为 "
            f"`{mlp['selected_inner_fit_warning_count']}/"
            f"{mlp['outer_fit_warning_count']}/"
            f"{mlp['full_data_inner_fit_warning_count']}/"
            f"{mlp['full_data_fit_warning_count']}`。"
            if mlp is not None
            else "本次未运行 MLP。"
        )
        sections.append(f"""## `{target}`

- 源标签单位：`{details['target_unit']}`
- 有效样本：`{details['available_sample_count']}`，材料类型：`{details['group_count']}`
- 最佳模型族：`{details['best_family_by_outer_mae']}`
- {mlp_text}

{chr(10).join(table)}
""")

    limitations = "\n".join(f"- {item}" for item in summary["limitations"])
    return f"""# CFRP 严格嵌套分组调参与 MLP 报告

## 本次实验回答什么

本报告比较 Mean、Ridge、Random Forest、SVR 和 MLP。外层每次完整留出一种材料类型；所有超参数选择都在外层训练材料内部再次按材料类型留一完成。外层测试材料及其真实值不会参与选参、模型拟合或区间校准。

这回答的是“神经网络能否迁移到一种没有见过的材料类型”，而不是“神经网络能否拟合已知材料试样”。

## 配置

- 搜索配置：`{summary['configuration']['search_profile']}`
- 选择指标：`{summary['evaluation']['selection_metric']}`
- 外层协议：`{summary['evaluation']['outer_split']}`
- 内层协议：`{summary['evaluation']['inner_split']}`
- 名义预测区间覆盖率：`{summary['configuration']['interval_coverage']:.0%}`
- 候选数量：`{json.dumps(summary['configuration']['candidate_counts'], ensure_ascii=False)}`

{chr(10).join(sections)}
## 如何解释

- 排名只使用外层 OOF MAE，不能使用全数据拟合成绩。
- 如果 MLP 没有超过 Ridge 或 SVR，不表示神经网络无用，而表示当前 62 行表格数据不足以证明它更好。
- `inner_search.csv` 保存每一折的全部候选成绩，可核查选参没有看到外层测试材料。
- 全数据模型只用于后续推理实验；它的模型卡保留外层 OOF 证据和数据哈希。
- 本模型预测标量性能，不是应力应变历史网络，更不是可直接写入 UMAT 的神经本构。

## 产物

- `model_comparison.csv`：各模型族外层 OOF 指标与排名。
- `fold_metrics.csv`：每个外层材料类型的误差和选中参数。
- `predictions.csv`：逐样本外层 OOF 预测、区间和参数来源。
- `inner_search.csv`：每个外层折内全部候选参数的内层 OOF 成绩。
- `models/`、`model_cards/`：全数据内层选参后重训的本地推理模型及证据。
- `figures/`：预测图和模型对比图。

## 限制

{limitations}
"""


def _prediction_columns() -> list[str]:
    return [
        "target",
        "target_unit",
        "family",
        "family_label",
        "fold_id",
        "test_group",
        "test_group_name",
        "sample_id",
        "source_row",
        "truth",
        "prediction",
        "residual",
        "absolute_error",
        "relative_error",
        "prediction_lower",
        "prediction_upper",
        "interval_half_width",
        "interval_covered",
        "calibration_sample_count",
        "selected_candidate_id",
        "selected_params_json",
        "inner_selection_mae",
        "fit_warning_count",
    ]


def _fold_metric_columns() -> list[str]:
    return [
        "target",
        "target_unit",
        "family",
        "family_label",
        "fold_id",
        "test_group",
        "test_group_name",
        "train_count",
        "test_count",
        "inner_group_count",
        "candidate_count",
        "selected_candidate_id",
        "selected_params_json",
        "inner_selection_mae",
        "inner_selection_fit_warning_count",
        "mae",
        "rmse",
        "r2",
        "median_absolute_error",
        "mean_relative_error",
        "bias",
        "max_absolute_error",
        "nrmse_by_range",
        "interval_empirical_coverage",
        "interval_mean_half_width",
        "calibration_sample_count",
        "interval_half_width",
        "fit_warning_count",
    ]


def _inner_search_columns() -> list[str]:
    return [
        "target",
        "target_unit",
        "family",
        "family_label",
        "scope",
        "outer_fold_id",
        "rank_by_inner_mae",
        "selected",
        "candidate_id",
        "params_json",
        "inner_sample_count",
        "inner_group_count",
        "inner_mae",
        "inner_rmse",
        "inner_r2",
        "inner_median_absolute_error",
        "inner_bias",
        "fit_warning_count",
    ]


def _comparison_columns() -> list[str]:
    return [
        "target",
        "target_unit",
        "rank_by_mae",
        "family",
        "family_label",
        "sample_count",
        "group_count",
        "candidate_count",
        "selected_candidate_unique_count",
        "most_selected_candidate_id",
        "most_selected_candidate_count",
        "outer_selected_candidates_json",
        "full_data_candidate_id",
        "full_data_params_json",
        "full_data_inner_mae",
        "selected_inner_fit_warning_count",
        "outer_fit_warning_count",
        "full_data_inner_fit_warning_count",
        "mae",
        "rmse",
        "r2",
        "median_absolute_error",
        "mean_relative_error",
        "bias",
        "max_absolute_error",
        "nrmse_by_range",
        "mae_improvement_vs_mean_pct",
        "beats_mean_baseline",
        "interval_empirical_coverage",
        "interval_mean_half_width",
        "interval_nominal_coverage",
        "interval_coverage_gap",
        "full_data_interval_half_width",
        "full_data_fit_warning_count",
        "evaluation_strategy",
        "selection_metric",
        "interval_method",
    ]


def _params_json(params: dict[str, Any]) -> str:
    return json.dumps(
        _jsonable(params), ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    return value


def _family_order(family: str) -> int:
    try:
        return DEFAULT_FAMILIES.index(family)
    except ValueError:
        return len(DEFAULT_FAMILIES)


def _format_number(value: Any) -> str:
    return "N/A" if value is None else f"{float(value):.4g}"


def _format_percent(value: Any) -> str:
    return "N/A" if value is None else f"{float(value):.1f}%"


def _format_ratio(value: Any) -> str:
    return "N/A" if value is None else f"{float(value):.1%}"


__all__ = [
    "DEFAULT_FAMILIES",
    "DEFAULT_OUTPUT_ROOT",
    "FAMILY_LABELS",
    "HyperparameterCandidate",
    "NestedModelRun",
    "SEARCH_PROFILES",
    "build_search_spaces",
    "train_cfrp_nested_models",
]
