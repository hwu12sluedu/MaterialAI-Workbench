"""Parameter-space Abaqus labels and leakage-safe composite surrogates."""

from __future__ import annotations

import csv
import json
import math
import pickle
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg", force=True)

import matplotlib.pyplot as plt
import numpy as np
from sklearn.base import clone
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import LeaveOneGroupOut
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from material_ai_workbench.config import WORKSPACE_ROOT
from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
    place_periodic_fibers,
)
from material_ai_workbench.periodic_sve_abaqus import (
    DATASET_ROW_FILE,
    PeriodicSVEAbaqusConfig,
    apply_external_validation_evidence,
    load_periodic_sve_abaqus_run,
    prepare_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
)

PARAMETER_STUDY_ROOT = WORKSPACE_ROOT / "sve_parameter_studies"
PLAN_FILE = "sve_parameter_plan.json"
RESULT_FILE = "sve_parameter_result.json"
DATASET_FILE = "sve_parameter_dataset.csv"
MODEL_COMPARISON_FILE = "surrogate_model_comparison.csv"
CHALLENGE_FILE = "unseen_parameter_predictions.csv"
LEARNING_CURVE_FILE = "surrogate_learning_curves.csv"
REPORT_FILE = "sve_parameter_surrogate_report_cn.md"
MODEL_PLOT_FILE = "surrogate_model_comparison.png"
CHALLENGE_PLOT_FILE = "unseen_parameter_validation.png"
LEARNING_PLOT_FILE = "surrogate_learning_curves.png"
TASK_FILE = "sve_parameter_task.json"

ACTION_RUN_NEXT = "run_next_sample"
ACTION_RUN_REMAINING = "run_remaining_samples"
ACTION_ANALYZE = "analyze_and_train"
PARAMETER_ACTIONS = (ACTION_RUN_NEXT, ACTION_RUN_REMAINING, ACTION_ANALYZE)
ACTIVE_TASK_STATES = {"queued", "running"}

TARGETS = ("E1", "E2", "E3", "G12", "G13", "G23", "nu12", "nu13", "nu23")
MODULUS_TARGETS = {"E1", "E2", "E3", "G12", "G13", "G23"}
FEATURES = (
    "target_vf",
    "solver_raster_vf",
    "fiber_count",
    "fiber_radius",
    "minimum_surface_gap",
    "fiber_e_mpa",
    "fiber_nu",
    "matrix_e_mpa",
    "matrix_nu",
    "s2_zero_lag",
    "s2_quarter_y",
    "s2_quarter_z",
    "s2_quarter_diagonal",
    "s2_mean",
)

_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_STUDY_DIR: Path | None = None


@dataclass
class SVEParameterStudyConfig:
    """Configuration for real-FE parameter exploration and surrogate training."""

    external_validation_result: Path
    name: str = "cfrp_parameter_surrogate"
    output_dir: Path = PARAMETER_STUDY_ROOT
    design_point_count: int = 6
    realizations_per_point: int = 2
    challenge_realizations: int = 2
    transverse_elements: int = 48
    extrusion_elements: int = 2
    raster_size: int = 128
    macro_strain: float = 0.001
    cpus: int = 2
    random_seed: int = 20260728
    target_vf_bounds: tuple[float, float] = (0.22, 0.38)
    fiber_count_bounds: tuple[int, int] = (8, 18)
    minimum_gap_bounds: tuple[float, float] = (0.001, 0.004)
    fiber_e_bounds_mpa: tuple[float, float] = (205_000.0, 245_000.0)
    fiber_nu_bounds: tuple[float, float] = (0.18, 0.22)
    matrix_e_bounds_mpa: tuple[float, float] = (2_800.0, 4_200.0)
    matrix_nu_bounds: tuple[float, float] = (0.32, 0.38)
    minimum_targets_beating_mean_baseline: int = 6
    challenge_modulus_relative_error_tolerance_percent: float = 12.0
    challenge_poisson_absolute_error_tolerance: float = 0.035


@dataclass(frozen=True)
class SVEParameterStudy:
    """Persistent state and artifacts for one parameter-surrogate study."""

    study_dir: Path
    plan_path: Path
    result_path: Path
    dataset_path: Path
    model_comparison_path: Path
    challenge_path: Path
    learning_curve_path: Path
    report_path: Path
    model_plot_path: Path
    challenge_plot_path: Path
    learning_plot_path: Path
    samples: tuple[dict[str, Any], ...]
    completed_count: int
    remaining_count: int
    result: dict[str, Any]
    task: dict[str, Any]

    @property
    def total_samples(self) -> int:
        return len(self.samples)

    @property
    def task_is_active(self) -> bool:
        return self.task.get("status") in ACTIVE_TASK_STATES


def create_sve_parameter_study(
    config: SVEParameterStudyConfig,
) -> SVEParameterStudy:
    """Prepare a Latin-hypercube training set and isolated challenge point."""

    _validate_config(config)
    external_path, external_result = _validated_external_evidence(
        config.external_validation_result
    )
    study_dir = _unique_dir(Path(config.output_dir), config.name)
    sves_root = study_dir / "sves"
    runs_root = study_dir / "runs"
    models_root = study_dir / "models"
    sves_root.mkdir(parents=True, exist_ok=False)
    runs_root.mkdir(parents=True, exist_ok=False)
    models_root.mkdir(parents=True, exist_ok=False)

    training_designs = _latin_hypercube_design(config)
    challenge_design = _challenge_design(config)
    designs = [
        {
            "design_point_id": f"train_{index:02d}",
            "split_role": "train",
            **values,
        }
        for index, values in enumerate(training_designs, start=1)
    ]
    designs.append(
        {
            "design_point_id": "challenge_01",
            "split_role": "challenge",
            **challenge_design,
        }
    )

    samples: list[dict[str, Any]] = []
    sample_index = 0
    for design in designs:
        realizations = (
            config.realizations_per_point
            if design["split_role"] == "train"
            else config.challenge_realizations
        )
        for realization_index in range(1, realizations + 1):
            sample_index += 1
            requested_seed = (
                int(config.random_seed)
                + sample_index * 101
                + realization_index * 17
            )
            feasible_seed = _find_feasible_seed(
                design,
                requested_seed=requested_seed,
            )
            sve = generate_periodic_sve(
                PeriodicSVEConfig(
                    name=(
                        f"{design['design_point_id']}_"
                        f"realization_{realization_index:02d}"
                    ),
                    output_dir=sves_root,
                    target_vf=float(design["target_vf"]),
                    fiber_count=int(design["fiber_count"]),
                    cell_size=1.0,
                    minimum_gap=float(design["minimum_gap"]),
                    raster_size=config.raster_size,
                    random_seed=feasible_seed,
                    max_attempts_per_fiber=50_000,
                )
            )
            run = prepare_periodic_sve_abaqus(
                PeriodicSVEAbaqusConfig(
                    source_sve_dir=sve.run_dir,
                    name=(
                        f"{design['design_point_id']}_"
                        f"r{realization_index:02d}"
                    ),
                    output_dir=runs_root,
                    transverse_elements=config.transverse_elements,
                    extrusion_elements=config.extrusion_elements,
                    macro_strain=config.macro_strain,
                    fiber_e=float(design["fiber_e_mpa"]),
                    fiber_nu=float(design["fiber_nu"]),
                    matrix_e=float(design["matrix_e_mpa"]),
                    matrix_nu=float(design["matrix_nu"]),
                    cpus=config.cpus,
                )
            )
            samples.append(
                {
                    "sample_index": sample_index,
                    "design_point_id": design["design_point_id"],
                    "split_role": design["split_role"],
                    "realization_index": realization_index,
                    "requested_random_seed": requested_seed,
                    "random_seed": feasible_seed,
                    "design": dict(design),
                    "sve_dir": str(sve.run_dir),
                    "run_dir": str(run.run_dir),
                    "status": "prepared",
                    "started_at": "",
                    "finished_at": "",
                    "error": "",
                }
            )
    plan = {
        "schema_version": 1,
        "study_id": study_dir.name,
        "created_at": _now(),
        "updated_at": _now(),
        "status": "prepared",
        "config": _json_ready(asdict(config)),
        "external_validation_result": str(external_path),
        "external_validation_benchmark_id": external_result["benchmark_id"],
        "design_points": designs,
        "samples": samples,
        "claim_boundary": (
            "Every target is a real six-loadcase Abaqus homogenization label. "
            "All realizations from the challenge parameter point remain excluded "
            "from feature scaling, model selection and fitting until final "
            "unseen-parameter evaluation."
        ),
    }
    _write_json(study_dir / PLAN_FILE, plan)
    return load_sve_parameter_study(study_dir)


def run_sve_parameter_study(
    study_dir: Path | str,
    *,
    max_samples: int | None = None,
    analyze: bool = True,
) -> SVEParameterStudy:
    """Run or resume real Abaqus labels and optionally train surrogates."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    external_path, external_result = _validated_external_evidence(
        Path(plan["external_validation_result"])
    )
    samples = list(plan["samples"])
    processed = 0
    for sample in samples:
        if sample.get("status") == "completed":
            continue
        if max_samples is not None and processed >= max(0, int(max_samples)):
            break
        sample.update(
            {
                "status": "running",
                "started_at": _now(),
                "finished_at": "",
                "error": "",
            }
        )
        _update_plan(root, plan, samples, status="running")
        try:
            run = solve_periodic_sve_abaqus(sample["run_dir"])
            if not run.summary.get("abaqus_labels_available"):
                raise RuntimeError(
                    f"Sample {sample['sample_index']} did not produce valid labels."
                )
            promoted = apply_external_validation_evidence(
                run.run_dir,
                evidence_path=external_path,
                verified=True,
                benchmark_id=str(external_result["benchmark_id"]),
                scope="solver_protocol",
            )
            if not promoted.summary.get("quality_gates", {}).get(
                "external_validation_available"
            ):
                raise RuntimeError("External solver-protocol evidence was not applied.")
            sample.update(
                {
                    "status": "completed",
                    "finished_at": _now(),
                    "label_status": promoted.summary.get("status"),
                }
            )
        except Exception as exc:
            sample.update(
                {
                    "status": "failed",
                    "finished_at": _now(),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            _update_plan(root, plan, samples, status="failed")
            raise
        processed += 1
        _update_plan(root, plan, samples, status="running")
    completed = all(sample.get("status") == "completed" for sample in samples)
    _update_plan(
        root,
        plan,
        samples,
        status="ready_for_analysis" if completed else "partially_completed",
    )
    if analyze and completed:
        return analyze_sve_parameter_study(root)
    return load_sve_parameter_study(root)


def analyze_sve_parameter_study(
    study_dir: Path | str,
) -> SVEParameterStudy:
    """Build the FE dataset, select models and open the unseen challenge group."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    samples = sorted(plan["samples"], key=lambda row: int(row["sample_index"]))
    if not samples or not all(row.get("status") == "completed" for row in samples):
        raise ValueError("All planned Abaqus samples must be completed first.")
    rows = _dataset_rows(samples)
    _write_csv(root / DATASET_FILE, rows)
    training = [row for row in rows if row["split_role"] == "train"]
    challenge = [row for row in rows if row["split_role"] == "challenge"]
    train_groups = sorted({row["design_point_id"] for row in training})
    challenge_groups = sorted({row["design_point_id"] for row in challenge})
    if set(train_groups) & set(challenge_groups):
        raise RuntimeError("Training and challenge groups overlap.")
    if len(train_groups) < 4:
        raise ValueError("At least four independent training design groups are required.")
    x_train = _matrix(training, FEATURES)
    x_challenge = _matrix(challenge, FEATURES)
    groups = np.asarray([row["design_point_id"] for row in training])

    comparison_rows: list[dict[str, Any]] = []
    challenge_rows: list[dict[str, Any]] = []
    learning_rows: list[dict[str, Any]] = []
    target_results: dict[str, Any] = {}
    models_dir = root / "models"
    for target in TARGETS:
        y_train = np.asarray([float(row[target]) for row in training], dtype=float)
        y_challenge = np.asarray(
            [float(row[target]) for row in challenge], dtype=float
        )
        baseline_oof = _group_mean_predictions(y_train, groups)
        baseline_metrics = _regression_metrics(y_train, baseline_oof)
        candidates = _candidate_models(int(plan["config"]["random_seed"]))
        candidate_payloads: list[dict[str, Any]] = []
        for model_name, model in candidates.items():
            predictions = _group_oof_predictions(
                model,
                x_train,
                y_train,
                groups,
            )
            metrics = _regression_metrics(y_train, predictions)
            row = {
                "target": target,
                "model": model_name,
                "evaluation": "leave_one_design_group_out",
                **metrics,
                "baseline_rmse": baseline_metrics["rmse"],
                "beats_mean_baseline": metrics["rmse"] < baseline_metrics["rmse"],
            }
            comparison_rows.append(row)
            candidate_payloads.append(
                {
                    "model_name": model_name,
                    "model": model,
                    "oof_predictions": predictions,
                    "metrics": metrics,
                }
            )
        selected = min(
            candidate_payloads,
            key=lambda item: (item["metrics"]["rmse"], item["model_name"]),
        )
        fitted = clone(selected["model"]).fit(x_train, y_train)
        predictions = np.asarray(fitted.predict(x_challenge), dtype=float)
        train_mean = float(np.mean(y_train))
        baseline_challenge = np.full_like(y_challenge, train_mean)
        residual_quantile = float(
            np.quantile(
                np.abs(y_train - selected["oof_predictions"]),
                0.90,
                method="higher",
            )
        )
        challenge_metrics = _regression_metrics(y_challenge, predictions)
        baseline_challenge_metrics = _regression_metrics(
            y_challenge,
            baseline_challenge,
        )
        model_path = models_dir / f"{target}_{selected['model_name']}.pkl"
        with model_path.open("wb") as handle:
            pickle.dump(
                {
                    "model": fitted,
                    "features": FEATURES,
                    "target": target,
                    "model_name": selected["model_name"],
                    "training_design_groups": train_groups,
                    "external_validation_result": plan[
                        "external_validation_result"
                    ],
                },
                handle,
            )
        for row, truth, prediction in zip(challenge, y_challenge, predictions):
            challenge_rows.append(
                {
                    "sample_id": row["sample_id"],
                    "design_point_id": row["design_point_id"],
                    "target": target,
                    "truth": float(truth),
                    "prediction": float(prediction),
                    "absolute_error": abs(float(prediction - truth)),
                    "relative_error_percent": (
                        abs(float(prediction - truth)) / abs(float(truth)) * 100.0
                        if abs(float(truth)) > 1.0e-12
                        else math.nan
                    ),
                    "prediction_lower_90": float(prediction - residual_quantile),
                    "prediction_upper_90": float(prediction + residual_quantile),
                    "interval_contains_truth": bool(
                        prediction - residual_quantile
                        <= truth
                        <= prediction + residual_quantile
                    ),
                    "mean_baseline_prediction": train_mean,
                }
            )
        target_results[target] = {
            "selected_model": selected["model_name"],
            "model_path": str(model_path),
            "grouped_cv": selected["metrics"],
            "grouped_mean_baseline": baseline_metrics,
            "beats_grouped_mean_baseline": bool(
                selected["metrics"]["rmse"] < baseline_metrics["rmse"]
            ),
            "challenge": challenge_metrics,
            "challenge_mean_baseline": baseline_challenge_metrics,
            "beats_challenge_mean_baseline": bool(
                challenge_metrics["rmse"] < baseline_challenge_metrics["rmse"]
            ),
            "conformal_absolute_residual_q90": residual_quantile,
        }
        learning_rows.extend(
            _learning_curve_rows(
                target,
                selected["model_name"],
                selected["model"],
                x_train,
                y_train,
                groups,
            )
        )

    _write_csv(root / MODEL_COMPARISON_FILE, comparison_rows)
    _write_csv(root / CHALLENGE_FILE, challenge_rows)
    _write_csv(root / LEARNING_CURVE_FILE, learning_rows)
    _plot_model_comparison(root / MODEL_PLOT_FILE, comparison_rows)
    _plot_challenge(root / CHALLENGE_PLOT_FILE, challenge_rows)
    _plot_learning_curves(root / LEARNING_PLOT_FILE, learning_rows)

    targets_beating_cv = sum(
        bool(payload["beats_grouped_mean_baseline"])
        for payload in target_results.values()
    )
    targets_beating_challenge = sum(
        bool(payload["beats_challenge_mean_baseline"])
        for payload in target_results.values()
    )
    challenge_modulus_errors = [
        row["relative_error_percent"]
        for row in challenge_rows
        if row["target"] in MODULUS_TARGETS
    ]
    challenge_poisson_errors = [
        row["absolute_error"]
        for row in challenge_rows
        if row["target"] not in MODULUS_TARGETS
    ]
    config = plan["config"]
    gates = {
        "all_real_fe_labels_available": all(
            bool(row["abaqus_labels_available"]) for row in rows
        ),
        "external_solver_protocol_verified": all(
            bool(row["external_validation_available"]) for row in rows
        ),
        "training_and_challenge_groups_disjoint": not bool(
            set(train_groups) & set(challenge_groups)
        ),
        "challenge_excluded_from_model_selection": True,
        "minimum_training_group_count_reached": len(train_groups) >= 4,
        "minimum_targets_beat_grouped_mean_baseline": targets_beating_cv
        >= int(config["minimum_targets_beating_mean_baseline"]),
        "all_unseen_modulus_predictions_within_tolerance": max(
            challenge_modulus_errors
        )
        <= float(config["challenge_modulus_relative_error_tolerance_percent"]),
        "all_unseen_poisson_predictions_within_tolerance": max(
            challenge_poisson_errors
        )
        <= float(config["challenge_poisson_absolute_error_tolerance"]),
    }
    verified = all(gates.values())
    result = {
        "schema_version": 1,
        "study_id": plan["study_id"],
        "analyzed_at": _now(),
        "status": "validated" if verified else "needs_more_data",
        "parameter_surrogate_verified": verified,
        "sample_count": len(rows),
        "training_sample_count": len(training),
        "challenge_sample_count": len(challenge),
        "training_design_group_count": len(train_groups),
        "challenge_design_group_count": len(challenge_groups),
        "features": list(FEATURES),
        "targets": list(TARGETS),
        "target_results": target_results,
        "targets_beating_grouped_mean_baseline": targets_beating_cv,
        "targets_beating_challenge_mean_baseline": targets_beating_challenge,
        "maximum_challenge_modulus_relative_error_percent": max(
            challenge_modulus_errors
        ),
        "maximum_challenge_poisson_absolute_error": max(
            challenge_poisson_errors
        ),
        "quality_gates": gates,
        "paths": {
            "dataset": str(root / DATASET_FILE),
            "model_comparison": str(root / MODEL_COMPARISON_FILE),
            "challenge_predictions": str(root / CHALLENGE_FILE),
            "learning_curves": str(root / LEARNING_CURVE_FILE),
            "models": str(models_dir),
        },
        "claim_boundary": (
            "The held-out challenge parameter group was not used for scaling, "
            "model comparison or fitting. Accuracy applies only to this bounded "
            "linear-elastic parameter space and this periodic SVE generator."
        ),
    }
    _write_json(root / RESULT_FILE, result)
    _write_report(root, result=result, plan=plan)
    _update_plan(root, plan, samples, status="completed")
    return load_sve_parameter_study(root)


def load_sve_parameter_study(study_dir: Path | str) -> SVEParameterStudy:
    """Load one parameter-surrogate study and persistent task state."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    samples = tuple(dict(row) for row in plan.get("samples", []))
    completed = sum(row.get("status") == "completed" for row in samples)
    return SVEParameterStudy(
        study_dir=root,
        plan_path=root / PLAN_FILE,
        result_path=root / RESULT_FILE,
        dataset_path=root / DATASET_FILE,
        model_comparison_path=root / MODEL_COMPARISON_FILE,
        challenge_path=root / CHALLENGE_FILE,
        learning_curve_path=root / LEARNING_CURVE_FILE,
        report_path=root / REPORT_FILE,
        model_plot_path=root / MODEL_PLOT_FILE,
        challenge_plot_path=root / CHALLENGE_PLOT_FILE,
        learning_plot_path=root / LEARNING_PLOT_FILE,
        samples=samples,
        completed_count=completed,
        remaining_count=max(0, len(samples) - completed),
        result=_read_json(root / RESULT_FILE, default={}),
        task=load_sve_parameter_task_status(root),
    )


def list_sve_parameter_studies(
    root: Path = PARAMETER_STUDY_ROOT,
) -> list[Path]:
    """List parameter studies, newest first."""

    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    studies = [
        path
        for path in base.iterdir()
        if path.is_dir() and (path / PLAN_FILE).is_file()
    ]
    return sorted(
        studies,
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )


def load_sve_parameter_task_status(study_dir: Path | str) -> dict[str, Any]:
    """Load background state and mark abandoned tasks as interrupted."""

    root = _validated_study_dir(study_dir)
    path = root / TASK_FILE
    if not path.is_file():
        return {"status": "idle"}
    state = _read_json(path)
    if state.get("status") not in ACTIVE_TASK_STATES:
        return state
    with _BACKGROUND_LOCK:
        active_here = (
            _ACTIVE_THREAD is not None
            and _ACTIVE_THREAD.is_alive()
            and _ACTIVE_STUDY_DIR == root
        )
    if active_here:
        return state
    state.update(
        {
            "status": "interrupted",
            "finished_at": _now(),
            "message": "The previous process ended before the task completed.",
        }
    )
    _write_json(path, state)
    return state


def start_sve_parameter_action(
    study_dir: Path | str,
    action: str,
) -> dict[str, Any]:
    """Start a non-blocking resumable parameter-study action."""

    if action not in PARAMETER_ACTIONS:
        raise ValueError(f"Unknown parameter-study action: {action}")
    root = _validated_study_dir(study_dir)
    global _ACTIVE_THREAD, _ACTIVE_STUDY_DIR
    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            raise RuntimeError(
                f"A parameter-study task is already running for {_ACTIVE_STUDY_DIR}."
            )
        task = {
            "task_id": uuid.uuid4().hex,
            "action": action,
            "status": "queued",
            "queued_at": _now(),
            "started_at": "",
            "finished_at": "",
            "message": "",
            "traceback": "",
        }
        _write_json(root / TASK_FILE, task)
        thread = threading.Thread(
            target=_run_background_action,
            args=(root, action, task["task_id"]),
            daemon=True,
            name=f"sve-parameter-{action}",
        )
        _ACTIVE_THREAD = thread
        _ACTIVE_STUDY_DIR = root
        thread.start()
    return task


def wait_for_sve_parameter_task(
    study_dir: Path | str,
    *,
    timeout_seconds: float = 900.0,
    poll_seconds: float = 0.1,
) -> dict[str, Any]:
    """Wait for a background action in tests or CLI orchestration."""

    root = _validated_study_dir(study_dir)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() <= deadline:
        state = _read_json(root / TASK_FILE, default={"status": "idle"})
        if state.get("status") not in ACTIVE_TASK_STATES:
            return state
        time.sleep(poll_seconds)
    raise TimeoutError(f"Parameter-study task did not finish: {root}")


def _run_background_action(root: Path, action: str, task_id: str) -> None:
    global _ACTIVE_THREAD, _ACTIVE_STUDY_DIR
    task_path = root / TASK_FILE
    state = _read_json(task_path)
    state.update({"status": "running", "started_at": _now()})
    _write_json(task_path, state)
    try:
        if action == ACTION_RUN_NEXT:
            study = run_sve_parameter_study(
                root,
                max_samples=1,
                analyze=False,
            )
        elif action == ACTION_RUN_REMAINING:
            study = run_sve_parameter_study(root, analyze=True)
        else:
            study = analyze_sve_parameter_study(root)
        state.update(
            {
                "status": "completed",
                "finished_at": _now(),
                "message": (
                    f"{study.completed_count}/{study.total_samples} samples complete."
                ),
            }
        )
    except Exception as exc:
        state.update(
            {
                "status": "failed",
                "finished_at": _now(),
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }
        )
    finally:
        _write_json(task_path, state)
        with _BACKGROUND_LOCK:
            if _ACTIVE_STUDY_DIR == root:
                _ACTIVE_THREAD = None
                _ACTIVE_STUDY_DIR = None


def _latin_hypercube_design(
    config: SVEParameterStudyConfig,
) -> list[dict[str, float | int]]:
    count = int(config.design_point_count)
    rng = np.random.default_rng(int(config.random_seed))
    bounds: list[tuple[str, tuple[float, float], bool]] = [
        ("target_vf", config.target_vf_bounds, False),
        (
            "fiber_count",
            (
                float(config.fiber_count_bounds[0]),
                float(config.fiber_count_bounds[1]),
            ),
            True,
        ),
        ("minimum_gap", config.minimum_gap_bounds, False),
        ("fiber_e_mpa", config.fiber_e_bounds_mpa, False),
        ("fiber_nu", config.fiber_nu_bounds, False),
        ("matrix_e_mpa", config.matrix_e_bounds_mpa, False),
        ("matrix_nu", config.matrix_nu_bounds, False),
    ]
    columns: dict[str, np.ndarray] = {}
    for name, (low, high), is_integer in bounds:
        values = (rng.permutation(count) + rng.uniform(size=count)) / count
        scaled = float(low) + values * (float(high) - float(low))
        if is_integer:
            scaled = np.rint(scaled).astype(int)
        columns[name] = scaled
    return [
        {
            name: int(values[index])
            if name == "fiber_count"
            else float(values[index])
            for name, values in columns.items()
        }
        for index in range(count)
    ]


def _challenge_design(config: SVEParameterStudyConfig) -> dict[str, float | int]:
    def midpoint(bounds: tuple[float, float]) -> float:
        return (float(bounds[0]) + float(bounds[1])) / 2.0

    return {
        "target_vf": midpoint(config.target_vf_bounds),
        "fiber_count": int(round(midpoint(config.fiber_count_bounds))),
        "minimum_gap": midpoint(config.minimum_gap_bounds),
        "fiber_e_mpa": midpoint(config.fiber_e_bounds_mpa),
        "fiber_nu": midpoint(config.fiber_nu_bounds),
        "matrix_e_mpa": midpoint(config.matrix_e_bounds_mpa),
        "matrix_nu": midpoint(config.matrix_nu_bounds),
    }


def _find_feasible_seed(
    design: dict[str, Any],
    *,
    requested_seed: int,
) -> int:
    radius = math.sqrt(
        float(design["target_vf"]) / (int(design["fiber_count"]) * math.pi)
    )
    for offset in range(100):
        seed = int(requested_seed) + offset
        try:
            place_periodic_fibers(
                fiber_count=int(design["fiber_count"]),
                radius=radius,
                minimum_gap=float(design["minimum_gap"]),
                random_seed=seed,
                max_attempts_per_fiber=50_000,
            )
            return seed
        except RuntimeError:
            continue
    raise RuntimeError(
        f"No feasible periodic realization found near seed {requested_seed}."
    )


def _dataset_rows(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sample in samples:
        run = load_periodic_sve_abaqus_run(sample["run_dir"])
        label = _read_json(run.run_dir / DATASET_ROW_FILE)
        gates = run.summary.get("quality_gates", {})
        design = sample["design"]
        row = {
            "sample_index": int(sample["sample_index"]),
            "sample_id": label["sample_id"],
            "design_point_id": sample["design_point_id"],
            "split_role": sample["split_role"],
            "realization_index": int(sample["realization_index"]),
            "requested_random_seed": int(sample["requested_random_seed"]),
            "random_seed": int(sample["random_seed"]),
            **label,
            "requested_minimum_gap": float(design["minimum_gap"]),
            "research_training_label_ready": bool(
                gates.get("pilot_training_label_ready")
                and gates.get("external_validation_available")
            ),
            "training_eligible": bool(
                sample["split_role"] == "train"
                and gates.get("pilot_training_label_ready")
                and gates.get("external_validation_available")
            ),
        }
        rows.append(row)
    return rows


def _matrix(rows: list[dict[str, Any]], features: tuple[str, ...]) -> np.ndarray:
    matrix = np.asarray(
        [[float(row[name]) for name in features] for row in rows],
        dtype=float,
    )
    if not np.all(np.isfinite(matrix)):
        raise ValueError("Surrogate feature matrix contains non-finite values.")
    return matrix


def _candidate_models(random_state: int) -> dict[str, Any]:
    return {
        "ridge": Pipeline(
            [
                ("scale", StandardScaler()),
                ("model", Ridge(alpha=0.1)),
            ]
        ),
        "random_forest": RandomForestRegressor(
            n_estimators=300,
            min_samples_leaf=1,
            random_state=random_state,
            n_jobs=1,
        ),
        "gradient_boosting": GradientBoostingRegressor(
            n_estimators=250,
            max_depth=2,
            learning_rate=0.04,
            loss="huber",
            random_state=random_state,
        ),
        "mlp": Pipeline(
            [
                ("scale", StandardScaler()),
                (
                    "model",
                    MLPRegressor(
                        hidden_layer_sizes=(12,),
                        activation="tanh",
                        solver="lbfgs",
                        alpha=0.01,
                        max_iter=1200,
                        max_fun=30_000,
                        tol=1.0e-3,
                        random_state=random_state,
                    ),
                ),
            ]
        ),
    }


def _group_oof_predictions(
    model: Any,
    x: np.ndarray,
    y: np.ndarray,
    groups: np.ndarray,
) -> np.ndarray:
    predictions = np.full_like(y, np.nan, dtype=float)
    splitter = LeaveOneGroupOut()
    for train_idx, test_idx in splitter.split(x, y, groups):
        fitted = clone(model).fit(x[train_idx], y[train_idx])
        predictions[test_idx] = fitted.predict(x[test_idx])
    if not np.all(np.isfinite(predictions)):
        raise RuntimeError("Grouped out-of-fold prediction is incomplete.")
    return predictions


def _group_mean_predictions(y: np.ndarray, groups: np.ndarray) -> np.ndarray:
    predictions = np.full_like(y, np.nan, dtype=float)
    splitter = LeaveOneGroupOut()
    dummy_x = np.zeros((len(y), 1), dtype=float)
    for train_idx, test_idx in splitter.split(dummy_x, y, groups):
        predictions[test_idx] = float(np.mean(y[train_idx]))
    return predictions


def _regression_metrics(
    truth: np.ndarray,
    prediction: np.ndarray,
) -> dict[str, float | None]:
    mae = float(mean_absolute_error(truth, prediction))
    rmse = float(mean_squared_error(truth, prediction) ** 0.5)
    denominator = float(np.mean(np.abs(truth)))
    relative_mae_percent = mae / denominator * 100.0 if denominator else math.nan
    r2: float | None = None
    if len(truth) >= 2:
        try:
            value = float(r2_score(truth, prediction))
            r2 = value if math.isfinite(value) else None
        except ValueError:
            r2 = None
    return {
        "mae": mae,
        "rmse": rmse,
        "relative_mae_percent": relative_mae_percent,
        "r2": r2,
    }


def _learning_curve_rows(
    target: str,
    model_name: str,
    model: Any,
    x: np.ndarray,
    y: np.ndarray,
    groups: np.ndarray,
) -> list[dict[str, Any]]:
    unique_groups = sorted(set(str(group) for group in groups))
    rows: list[dict[str, Any]] = []
    for count in range(3, len(unique_groups) + 1):
        selected_groups = set(unique_groups[:count])
        mask = np.asarray([str(group) in selected_groups for group in groups])
        subset_x = x[mask]
        subset_y = y[mask]
        subset_groups = groups[mask]
        predictions = _group_oof_predictions(
            model,
            subset_x,
            subset_y,
            subset_groups,
        )
        metrics = _regression_metrics(subset_y, predictions)
        rows.append(
            {
                "target": target,
                "model": model_name,
                "training_group_count": count,
                "sample_count": int(np.count_nonzero(mask)),
                "grouped_cv_rmse": metrics["rmse"],
                "grouped_cv_relative_mae_percent": metrics[
                    "relative_mae_percent"
                ],
            }
        )
    return rows


def _plot_model_comparison(
    path: Path,
    rows: list[dict[str, Any]],
) -> None:
    models = sorted({row["model"] for row in rows})
    targets = list(TARGETS)
    figure, axis = plt.subplots(figsize=(12, 5.5))
    x = np.arange(len(targets), dtype=float)
    width = 0.8 / len(models)
    for index, model in enumerate(models):
        selected = {
            row["target"]: float(row["rmse"]) / float(row["baseline_rmse"])
            for row in rows
            if row["model"] == model
        }
        axis.bar(
            x - 0.4 + width / 2 + index * width,
            [selected[target] for target in targets],
            width,
            label=model,
        )
    axis.axhline(1.0, color="#222222", linestyle="--", linewidth=1.2)
    axis.set_xticks(x)
    axis.set_xticklabels(targets)
    axis.set_ylabel("Grouped CV RMSE / mean-baseline RMSE")
    axis.set_title("Leakage-safe surrogate model comparison")
    axis.grid(axis="y", alpha=0.25)
    axis.legend(ncol=2)
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def _plot_challenge(path: Path, rows: list[dict[str, Any]]) -> None:
    aggregated: dict[str, dict[str, float]] = {}
    for target in TARGETS:
        selected = [row for row in rows if row["target"] == target]
        aggregated[target] = {
            "truth": float(np.mean([row["truth"] for row in selected])),
            "prediction": float(np.mean([row["prediction"] for row in selected])),
        }
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    for axis, targets, title in (
        (axes[0], list(TARGETS[:6]), "Unseen parameter: elastic moduli"),
        (axes[1], list(TARGETS[6:]), "Unseen parameter: Poisson ratios"),
    ):
        x = np.arange(len(targets), dtype=float)
        width = 0.36
        axis.bar(
            x - width / 2,
            [aggregated[target]["truth"] for target in targets],
            width,
            label="Abaqus truth",
            color="#26734d",
        )
        axis.bar(
            x + width / 2,
            [aggregated[target]["prediction"] for target in targets],
            width,
            label="Surrogate",
            color="#315b9a",
        )
        axis.set_xticks(x)
        axis.set_xticklabels(targets)
        axis.set_title(title)
        axis.grid(axis="y", alpha=0.25)
        axis.legend()
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def _plot_learning_curves(path: Path, rows: list[dict[str, Any]]) -> None:
    figure, axis = plt.subplots(figsize=(10, 5.5))
    for target in TARGETS:
        selected = sorted(
            (row for row in rows if row["target"] == target),
            key=lambda row: int(row["training_group_count"]),
        )
        axis.plot(
            [row["training_group_count"] for row in selected],
            [row["grouped_cv_relative_mae_percent"] for row in selected],
            marker="o",
            linewidth=1.3,
            label=target,
        )
    axis.set_xlabel("Independent training design groups")
    axis.set_ylabel("Grouped CV relative MAE (%)")
    axis.set_title("Surrogate learning curves")
    axis.grid(alpha=0.25)
    axis.legend(ncol=3)
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def _write_report(
    root: Path,
    *,
    result: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    target_rows = "\n".join(
        "| {target} | {selected_model} | {cv:.3f}% | {challenge:.3f}% | "
        "{beats} |".format(
            target=target,
            selected_model=payload["selected_model"],
            cv=float(payload["grouped_cv"]["relative_mae_percent"]),
            challenge=float(payload["challenge"]["relative_mae_percent"]),
            beats=payload["beats_challenge_mean_baseline"],
        )
        for target, payload in result["target_results"].items()
    )
    gate_rows = "\n".join(
        f"| {name} | {value} |"
        for name, value in result["quality_gates"].items()
    )
    body = f"""# SVE 参数空间与代理模型报告

## 结论

- 状态：`{result["status"]}`
- 参数代理模型质量门：`{result["parameter_surrogate_verified"]}`
- 真实 Abaqus 样本：`{result["sample_count"]}`
- 训练参数组：`{result["training_design_group_count"]}`
- 独立挑战参数组：`{result["challenge_design_group_count"]}`
- 通过训练组均值基线的目标数：`{result["targets_beating_grouped_mean_baseline"]}/9`
- 通过挑战组均值基线的目标数：`{result["targets_beating_challenge_mean_baseline"]}/9`

## 防泄漏协议

同一参数点的随机微结构使用同一个 `design_point_id`。模型比较采用
Leave-One-Design-Group-Out，缩放器只在每个训练折内拟合。
`challenge_01` 在模型选择完成前完全不可见，最后才与真实 Abaqus 标签比较。

## 模型结果

| 目标 | 选中模型 | 分组 CV 相对 MAE | 挑战组相对 MAE | 优于挑战均值 |
|---|---|---:|---:|---|
{target_rows}

## 质量门

| 门 | 结果 |
|---|---|
{gate_rows}

## 参数范围

```json
{json.dumps(plan["config"], ensure_ascii=False, indent=2)}
```

## 证据边界

{result["claim_boundary"]}

本研究属于线弹性圆纤维周期 SVE 代理模型，不外推到界面损伤、非线性基体、
孔隙、编织、短纤维或超出本参数范围的材料体系。
"""
    (root / REPORT_FILE).write_text(body, encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ValueError(f"Cannot write an empty CSV: {path}")
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _validated_external_evidence(path: Path) -> tuple[Path, dict[str, Any]]:
    evidence = Path(path).expanduser().resolve()
    payload = _read_json(evidence)
    if not payload.get("external_validation_verified"):
        raise ValueError("External validation evidence has not passed.")
    if not payload.get("benchmark_id"):
        raise ValueError("External validation evidence has no benchmark_id.")
    return evidence, payload


def _validate_config(config: SVEParameterStudyConfig) -> None:
    _validated_external_evidence(config.external_validation_result)
    if config.design_point_count < 4:
        raise ValueError("design_point_count must be at least 4.")
    if config.realizations_per_point < 2:
        raise ValueError("realizations_per_point must be at least 2.")
    if config.challenge_realizations < 1:
        raise ValueError("challenge_realizations must be positive.")
    if config.transverse_elements < 16:
        raise ValueError("transverse_elements must be at least 16.")
    if config.raster_size < config.transverse_elements:
        raise ValueError("raster_size must not be smaller than the solver mesh.")
    if config.cpus < 1:
        raise ValueError("cpus must be positive.")
    if not 0.0 < config.macro_strain <= 0.02:
        raise ValueError("macro_strain must be in (0, 0.02].")
    if not 0.05 <= config.target_vf_bounds[0] < config.target_vf_bounds[1] <= 0.5:
        raise ValueError("target_vf_bounds must be ordered within [0.05, 0.5].")
    if config.minimum_targets_beating_mean_baseline not in range(1, 10):
        raise ValueError(
            "minimum_targets_beating_mean_baseline must be between 1 and 9."
        )


def _update_plan(
    root: Path,
    plan: dict[str, Any],
    samples: list[dict[str, Any]],
    *,
    status: str,
) -> None:
    plan.update(
        {
            "updated_at": _now(),
            "status": status,
            "samples": samples,
        }
    )
    _write_json(root / PLAN_FILE, plan)


def _validated_study_dir(study_dir: Path | str) -> Path:
    root = Path(study_dir).expanduser().resolve()
    if not (root / PLAN_FILE).is_file():
        raise FileNotFoundError(f"SVE parameter study not found: {root}")
    return root


def _read_json(
    path: Path,
    *,
    default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not path.is_file():
        if default is not None:
            return default
        raise FileNotFoundError(path)
    for attempt in range(20):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            if attempt == 19:
                raise
            time.sleep(0.025)
    raise RuntimeError("unreachable")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(_json_ready(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    for attempt in range(20):
        try:
            temporary.replace(path)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.025)


def _unique_dir(root: Path, name: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = root / f"{prefix}_{_safe_name(name)}"
    candidate = base
    index = 2
    while candidate.exists():
        candidate = root / f"{base.name}_{index}"
        index += 1
    return candidate


def _safe_name(value: str) -> str:
    return "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(value).strip()
    ).strip("_") or "sve_parameter_study"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _json_ready(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    return value
