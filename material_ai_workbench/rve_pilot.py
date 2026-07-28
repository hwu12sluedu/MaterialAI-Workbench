"""Quality-gated elastic RVE pilot inspired by Pathan et al. (2019).

This module deliberately implements a small method-validation study rather
than claiming to reproduce the paper's 1,800-sample nonlinear dataset.
"""

from __future__ import annotations

import csv
import json
import math
import pickle
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import matplotlib

matplotlib.use("Agg", force=True)

import matplotlib.pyplot as plt
import numpy as np
from sklearn.decomposition import PCA
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import LeaveOneOut
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from material_ai_workbench.composite_workflow import (
    CompositePlateConfig,
    run_abaqus_build,
    run_composite_plate_workflow,
    write_abaqus_build_script,
    write_material_card,
    write_odb_postprocess_script,
)
from material_ai_workbench.config import (
    ABAQUS_BAT,
    ABAQUS_SMAPYTHON,
    WORKSPACE_ROOT,
)
from material_ai_workbench.rve_homogenization import (
    ENGINEERING_CONSTANT_KEYS,
    HomogenizationDataError,
    orthotropic_stiffness_from_engineering_constants,
)

PATHAN_2019_URL = "https://www.nature.com/articles/s41598-019-50144-w"
CORE_PATHAN_TARGETS = ("E2", "E3", "G23")
MODEL_NAMES = ("mean", "ridge", "random_forest", "gradient_boosting", "mlp")
FEATURE_VIEWS = ("engineering_tabular", "two_point_pca")
TABULAR_FEATURES = (
    "actual_vf",
    "fiber_count",
    "fiber_radius_normalized",
)


@dataclass
class RVEPilotConfig:
    """Configuration for the 12-sample regular-array elastic pilot."""

    name: str = "pathan_regular_array_elastic_pilot"
    output_dir: Path = WORKSPACE_ROOT / "rve_pilots"
    training_fiber_counts: tuple[int, ...] = (4, 9)
    training_volume_fractions: tuple[float, ...] = (0.15, 0.30, 0.45, 0.60)
    external_fiber_count: int = 16
    external_volume_fractions: tuple[float, ...] = (0.08, 0.18, 0.33, 0.50)
    fiber_e_mpa: float = 30_000.0
    fiber_nu: float = 0.20
    matrix_e_mpa: float = 3_000.0
    matrix_nu: float = 0.30
    micro_nx: int = 2
    micro_ny: int = 18
    micro_nz: int = 18
    micro_load_strain: float = 0.001
    cpus: int = 4
    random_seed: int = 20260724
    abaqus_bat: Path = ABAQUS_BAT
    smapython: Path = ABAQUS_SMAPYTHON
    run_plate_validation: bool = True
    plate_validation_target_vf: float = 0.33


@dataclass
class RVEPilotRun:
    """Paths and summary from a created or resumed pilot."""

    run_dir: Path
    plan_path: Path
    dataset_path: Path
    metrics_path: Path
    predictions_path: Path
    report_path: Path
    result: dict[str, Any]


def create_rve_elastic_pilot_plan(config: RVEPilotConfig) -> RVEPilotRun:
    """Create a resumable 8-training plus 4-external RVE study plan."""

    _validate_config(config)
    run_dir = _unique_dir(Path(config.output_dir), config.name)
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "runs").mkdir()
    (run_dir / "two_point_features").mkdir()
    samples = _sample_plan(config)
    plan_path = run_dir / "pilot_plan.json"
    dataset_path = run_dir / "pilot_dataset.csv"
    metrics_path = run_dir / "model_metrics.json"
    predictions_path = run_dir / "model_predictions.csv"
    report_path = run_dir / "pathan_method_comparison_cn.md"
    payload = {
        "schema_version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "study_type": "small_sample_method_validation",
        "paper_reference": {
            "title": (
                "Predictions of the mechanical properties of unidirectional "
                "fibre composites by supervised machine learning"
            ),
            "authors": "Pathan et al.",
            "year": 2019,
            "url": PATHAN_2019_URL,
        },
        "claim_boundary": (
            "This 12-sample 3D elastic regular-array pilot validates the local "
            "FE-to-ML workflow. It is not a reproduction of the paper's "
            "1,800 random 2D elastic-plastic SVEs."
        ),
        "config": _json_ready(asdict(config)),
        "samples": samples,
        "paths": {
            "run_dir": str(run_dir),
            "dataset": str(dataset_path),
            "metrics": str(metrics_path),
            "predictions": str(predictions_path),
            "report": str(report_path),
        },
    }
    _write_json(plan_path, payload)
    _write_csv(run_dir / "samples.csv", samples)
    report_path.write_text(_initial_report(payload), encoding="utf-8")
    return RVEPilotRun(
        run_dir,
        plan_path,
        dataset_path,
        metrics_path,
        predictions_path,
        report_path,
        payload,
    )


def run_rve_elastic_pilot_plan(
    plan_dir: Path | str,
    *,
    max_samples: int | None = None,
    analyze: bool = True,
    run_plate_validation: bool | None = None,
) -> RVEPilotRun:
    """Run or resume planned Abaqus RVE jobs and optionally analyze labels."""

    root = Path(plan_dir)
    plan_path = root / "pilot_plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    config = _config_from_payload(plan["config"])
    processed = 0
    for sample in plan["samples"]:
        if sample.get("status") in {"completed", "quality_rejected"}:
            continue
        if max_samples is not None and processed >= max_samples:
            break
        sample["started_at"] = datetime.now().isoformat(timespec="seconds")
        print(
            f"[RVE pilot] starting {sample['sample_id']} "
            f"({sample['split']}, Vf={sample['target_vf']}, "
            f"fibers={sample['fiber_count']})",
            flush=True,
        )
        try:
            workflow_config = _workflow_config(config, sample, root / "runs")
            workflow = run_composite_plate_workflow(workflow_config)
            manifest = json.loads(workflow.manifest_path.read_text(encoding="utf-8"))
            quality = manifest.get("rve_training_quality", {})
            accepted = bool(
                quality.get("quality_gates", {}).get(
                    "pilot_training_label_ready", False
                )
            )
            sample["status"] = "completed" if accepted else "quality_rejected"
            sample["accepted_for_training"] = accepted
            sample["workflow_run_dir"] = str(workflow.run_dir)
            sample["manifest_path"] = str(workflow.manifest_path)
            sample["quality_path"] = str(workflow.run_dir / "rve_training_quality.json")
            sample["solver_status"] = manifest.get("pbc_homogenization", {}).get(
                "status"
            )
        except Exception as exc:
            sample["status"] = "failed"
            sample["accepted_for_training"] = False
            sample["error"] = f"{type(exc).__name__}: {exc}"
        sample["finished_at"] = datetime.now().isoformat(timespec="seconds")
        print(
            f"[RVE pilot] {sample['sample_id']}: {sample['status']} "
            f"(solver={sample.get('solver_status', 'not_available')})",
            flush=True,
        )
        processed += 1
        plan["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json(plan_path, plan)
        _write_csv(root / "samples.csv", plan["samples"])

    dataset_rows = build_rve_pilot_dataset(root)
    plan["dataset_summary"] = {
        "row_count": len(dataset_rows),
        "accepted_count": sum(
            bool(row.get("accepted_for_training")) for row in dataset_rows
        ),
        "training_count": sum(
            bool(row.get("accepted_for_training")) and row.get("split") == "training"
            for row in dataset_rows
        ),
        "external_count": sum(
            bool(row.get("accepted_for_training"))
            and row.get("split") == "external_regular_array"
            for row in dataset_rows
        ),
    }
    _write_json(plan_path, plan)
    if analyze and plan["dataset_summary"]["training_count"] >= 4:
        should_run_plate = (
            config.run_plate_validation
            if run_plate_validation is None
            else bool(run_plate_validation)
        )
        return analyze_rve_elastic_pilot(
            root,
            run_plate_validation=should_run_plate,
        )
    result = {
        "status": "samples_processed",
        "dataset_summary": plan["dataset_summary"],
    }
    report_path = root / "pathan_method_comparison_cn.md"
    report_path.write_text(_initial_report(plan), encoding="utf-8")
    return _run_result(root, result)


def run_pathan_elastic_pilot(
    config: RVEPilotConfig | None = None,
) -> RVEPilotRun:
    """Create and execute the complete small-sample pilot."""

    created = create_rve_elastic_pilot_plan(config or RVEPilotConfig())
    return run_rve_elastic_pilot_plan(created.run_dir)


def rerun_rve_pilot_plate_validation(
    plan_dir: Path | str,
) -> RVEPilotRun:
    """Rerun only the paired 3D plate validation from frozen ML artifacts."""

    root = Path(plan_dir)
    config = _load_plan_config(root)
    unseen = json.loads(
        (root / "unseen_material_prediction.json").read_text(encoding="utf-8")
    )
    metrics = json.loads((root / "model_metrics.json").read_text(encoding="utf-8"))
    rows = _read_csv(root / "pilot_dataset.csv")
    plot_path = root / "selected_model_prediction_vs_truth.png"
    plate_result = _run_plate_validation_pair(root, config, unseen)
    _write_json(root / "plate_validation_summary.json", plate_result)
    report_path = root / "pathan_method_comparison_cn.md"
    report_path.write_text(
        _final_report(
            root,
            rows,
            metrics,
            unseen,
            plate_result,
            plot_path,
        ),
        encoding="utf-8",
    )
    result_path = root / "pilot_result.json"
    result = (
        json.loads(result_path.read_text(encoding="utf-8"))
        if result_path.exists()
        else {"status": "completed"}
    )
    result["plate_validation"] = plate_result
    result["report"] = str(report_path)
    _write_json(result_path, result)
    return _run_result(root, result)


def build_rve_pilot_dataset(plan_dir: Path | str) -> list[dict[str, Any]]:
    """Build labels only from quality-gated strict-PBC Abaqus summaries."""

    root = Path(plan_dir)
    plan = json.loads((root / "pilot_plan.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    feature_payload: dict[str, np.ndarray] = {}
    for sample in plan["samples"]:
        manifest_path = sample.get("manifest_path")
        if not manifest_path or not Path(manifest_path).exists():
            continue
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        workflow_root = Path(manifest_path).parent
        quality = manifest.get("rve_training_quality", {})
        gates = quality.get("quality_gates", {})
        accepted = bool(gates.get("pilot_training_label_ready", False))
        pbc = manifest.get("pbc_homogenization", {})
        constants = pbc.get("homogenized_properties", {}) if accepted else {}
        layout = json.loads(
            (workflow_root / "micro_rve" / "fiber_layout.json").read_text(
                encoding="utf-8"
            )
        )
        phase_map = workflow_root / "micro_rve" / "phase_map.csv"
        two_point = _two_point_features(phase_map)
        feature_path = root / "two_point_features" / f"{sample['sample_id']}.npy"
        np.save(feature_path, two_point)
        feature_payload[sample["sample_id"]] = two_point
        phase_fractions = quality.get("phase_fractions", {})
        resolution = quality.get("resolution", {})
        constitutive = pbc.get("constitutive_reconstruction", {})
        quality_metrics = constitutive.get("quality_metrics", {})
        row: dict[str, Any] = {
            "sample_id": sample["sample_id"],
            "split": sample["split"],
            "accepted_for_training": accepted,
            "solver_status": pbc.get("status"),
            "target_vf": float(sample["target_vf"]),
            "actual_vf": float(phase_fractions.get("fiber", layout["actual_vf"])),
            "fiber_count": int(sample["fiber_count"]),
            "fiber_radius_normalized": float(layout["fiber_radius_normalized"]),
            "fiber_e_mpa": float(plan["config"]["fiber_e_mpa"]),
            "fiber_nu": float(plan["config"]["fiber_nu"]),
            "matrix_e_mpa": float(plan["config"]["matrix_e_mpa"]),
            "matrix_nu": float(plan["config"]["matrix_nu"]),
            "fiber_diameter_cells": float(
                resolution.get("fiber_diameter_cells_transverse", math.nan)
            ),
            "phase_mismatch_ratio": float(
                quality.get("periodic_phase_map", {}).get(
                    "maximum_mismatch_ratio", math.nan
                )
            ),
            "symmetry_error_ratio": float(
                quality_metrics.get("symmetry_error_ratio", math.nan)
            ),
            "normal_shear_coupling_ratio": float(
                quality_metrics.get("normal_shear_coupling_ratio", math.nan)
            ),
            "two_point_feature_path": str(feature_path),
            "workflow_run_dir": str(workflow_root),
        }
        for key in ENGINEERING_CONSTANT_KEYS:
            row[key] = float(constants[key]) if accepted and key in constants else ""
        rows.append(row)

    _write_csv(root / "pilot_dataset.csv", rows)
    if feature_payload:
        np.savez_compressed(root / "two_point_features.npz", **feature_payload)
    return rows


def analyze_rve_elastic_pilot(
    plan_dir: Path | str,
    *,
    run_plate_validation: bool = False,
) -> RVEPilotRun:
    """Train fixed small-sample baselines with LOOCV and external testing."""

    root = Path(plan_dir)
    rows = _read_csv(root / "pilot_dataset.csv")
    accepted = [row for row in rows if _as_bool(row["accepted_for_training"])]
    training_rows = [row for row in accepted if row["split"] == "training"]
    external_rows = [
        row for row in accepted if row["split"] == "external_regular_array"
    ]
    if len(training_rows) < 4:
        raise ValueError(
            "At least four quality-gated training RVE labels are required."
        )

    feature_matrices = {
        "engineering_tabular": _tabular_matrix(training_rows),
        "two_point_pca": _two_point_matrix(training_rows),
    }
    external_matrices = {
        "engineering_tabular": _tabular_matrix(external_rows),
        "two_point_pca": _two_point_matrix(external_rows),
    }
    prediction_rows: list[dict[str, Any]] = []
    metric_rows: list[dict[str, Any]] = []
    selected: dict[str, dict[str, Any]] = {}
    saved_models: dict[str, Any] = {}

    for target in ENGINEERING_CONSTANT_KEYS:
        y_train = np.asarray([float(row[target]) for row in training_rows], dtype=float)
        y_external = np.asarray(
            [float(row[target]) for row in external_rows], dtype=float
        )
        candidates: list[dict[str, Any]] = []
        for view in FEATURE_VIEWS:
            x_train = feature_matrices[view]
            x_external = external_matrices[view]
            for model_name in MODEL_NAMES:
                oof = _loocv_predictions(
                    x_train,
                    y_train,
                    model_name=model_name,
                    feature_view=view,
                )
                estimator = _make_estimator(
                    model_name,
                    view,
                    sample_count=len(y_train),
                    feature_count=x_train.shape[1],
                )
                estimator.fit(x_train, y_train)
                external_prediction = (
                    np.asarray(estimator.predict(x_external), dtype=float)
                    if len(external_rows)
                    else np.asarray([], dtype=float)
                )
                loo_metrics = _metrics(y_train, oof)
                external_metrics = (
                    _metrics(y_external, external_prediction)
                    if len(external_rows)
                    else {}
                )
                candidate = {
                    "target": target,
                    "feature_view": view,
                    "model": model_name,
                    "loocv": loo_metrics,
                    "external_regular_array": external_metrics,
                }
                candidates.append(candidate)
                metric_rows.extend(
                    [
                        {
                            "target": target,
                            "feature_view": view,
                            "model": model_name,
                            "protocol": "loocv_training_4_and_9_fibers",
                            **loo_metrics,
                        },
                        {
                            "target": target,
                            "feature_view": view,
                            "model": model_name,
                            "protocol": "external_unseen_16_fibers",
                            **external_metrics,
                        },
                    ]
                )
                prediction_rows.extend(
                    _prediction_records(
                        training_rows,
                        target,
                        view,
                        model_name,
                        "loocv_training_4_and_9_fibers",
                        y_train,
                        oof,
                    )
                )
                prediction_rows.extend(
                    _prediction_records(
                        external_rows,
                        target,
                        view,
                        model_name,
                        "external_unseen_16_fibers",
                        y_external,
                        external_prediction,
                    )
                )
        winner = min(
            candidates,
            key=lambda item: (
                float(item["loocv"]["rmse"]),
                MODEL_NAMES.index(item["model"]),
            ),
        )
        selected[target] = winner
        selected_view = winner["feature_view"]
        selected_model = winner["model"]
        final_estimator = _make_estimator(
            selected_model,
            selected_view,
            sample_count=len(y_train),
            feature_count=feature_matrices[selected_view].shape[1],
        )
        final_estimator.fit(feature_matrices[selected_view], y_train)
        saved_models[target] = {
            "feature_view": selected_view,
            "model_name": selected_model,
            "estimator": final_estimator,
            "tabular_features": list(TABULAR_FEATURES),
        }

    metrics_payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "study_type": "small_sample_method_validation",
        "training_sample_count": len(training_rows),
        "external_sample_count": len(external_rows),
        "targets": list(ENGINEERING_CONSTANT_KEYS),
        "core_paper_aligned_targets": list(CORE_PATHAN_TARGETS),
        "feature_views": list(FEATURE_VIEWS),
        "models": list(MODEL_NAMES),
        "selection_rule": (
            "Minimum training-set LOOCV RMSE. The external 16-fiber set is "
            "never used for model selection."
        ),
        "selected_models": selected,
        "all_metrics": metric_rows,
        "claim_boundary": (
            "Twelve deterministic regular-array 3D elastic RVEs are insufficient "
            "for a deployable composite surrogate or a paper reproduction."
        ),
    }
    _write_json(root / "model_metrics.json", metrics_payload)
    _write_csv(root / "model_metrics.csv", metric_rows)
    _write_csv(root / "model_predictions.csv", prediction_rows)
    with (root / "selected_models.pkl").open("wb") as handle:
        pickle.dump(saved_models, handle)

    unseen_prediction = _predict_selected_external(
        training_rows,
        external_rows,
        external_matrices,
        selected,
        saved_models,
        target_vf=_load_plan_config(root).plate_validation_target_vf,
    )
    _write_json(root / "unseen_material_prediction.json", unseen_prediction)
    plate_result: dict[str, Any] = {"status": "not_requested"}
    if run_plate_validation and unseen_prediction.get("sample_id"):
        plate_result = _run_plate_validation_pair(
            root,
            _load_plan_config(root),
            unseen_prediction,
        )
    _write_json(root / "plate_validation_summary.json", plate_result)
    plot_path = root / "selected_model_prediction_vs_truth.png"
    _plot_selected_predictions(
        plot_path,
        prediction_rows,
        selected,
        CORE_PATHAN_TARGETS,
    )
    report_path = root / "pathan_method_comparison_cn.md"
    report_path.write_text(
        _final_report(
            root,
            rows,
            metrics_payload,
            unseen_prediction,
            plate_result,
            plot_path,
        ),
        encoding="utf-8",
    )
    result = {
        "status": "completed",
        "training_sample_count": len(training_rows),
        "external_sample_count": len(external_rows),
        "selected_models": selected,
        "unseen_material_prediction": unseen_prediction,
        "plate_validation": plate_result,
        "report": str(report_path),
    }
    _write_json(root / "pilot_result.json", result)
    return _run_result(root, result)


def _sample_plan(config: RVEPilotConfig) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    index = 1
    for fiber_count in config.training_fiber_counts:
        for target_vf in config.training_volume_fractions:
            samples.append(
                _sample_row(index, "training", fiber_count, target_vf, config)
            )
            index += 1
    for target_vf in config.external_volume_fractions:
        samples.append(
            _sample_row(
                index,
                "external_regular_array",
                config.external_fiber_count,
                target_vf,
                config,
            )
        )
        index += 1
    return samples


def _sample_row(
    index: int,
    split: str,
    fiber_count: int,
    target_vf: float,
    config: RVEPilotConfig,
) -> dict[str, Any]:
    return {
        "sample_id": f"rve_{index:02d}_n{fiber_count}_vf{int(round(target_vf * 100)):02d}",
        "split": split,
        "fiber_count": int(fiber_count),
        "target_vf": float(target_vf),
        "random_seed": int(config.random_seed + index),
        "status": "pending",
        "accepted_for_training": False,
    }


def _workflow_config(
    config: RVEPilotConfig,
    sample: dict[str, Any],
    output_dir: Path,
) -> CompositePlateConfig:
    return CompositePlateConfig(
        name=sample["sample_id"],
        output_dir=output_dir,
        fiber_volume_fraction=float(sample["target_vf"]),
        fiber_e=config.fiber_e_mpa,
        fiber_nu=config.fiber_nu,
        matrix_e=config.matrix_e_mpa,
        matrix_nu=config.matrix_nu,
        interface_efficiency=1.0,
        interface_thickness_ratio=0.0,
        micro_fiber_count=int(sample["fiber_count"]),
        micro_nx=config.micro_nx,
        micro_ny=config.micro_ny,
        micro_nz=config.micro_nz,
        micro_load_strain=config.micro_load_strain,
        random_seed=int(sample["random_seed"]),
        abaqus_bat=config.abaqus_bat,
        smapython=config.smapython,
        cpus=config.cpus,
        run_pbc_homogenization=True,
        use_abaqus_homogenization=True,
        run_abaqus=False,
        submit_job=False,
        fiber_geometry_mode="ud",
        fiber_orientation_spread_deg=0.0,
        fiber_length_normalized=2.2,
        fiber_length_std=0.0,
    )


def _two_point_features(phase_map: Path) -> np.ndarray:
    rows = _read_csv(phase_map)
    if not rows:
        raise ValueError(f"Empty phase map: {phase_map}")
    first_ix = min(int(row["ix"]) for row in rows)
    layer = [row for row in rows if int(row["ix"]) == first_ix]
    ny = max(int(row["iy"]) for row in layer) + 1
    nz = max(int(row["iz"]) for row in layer) + 1
    fiber = np.zeros((ny, nz), dtype=float)
    for row in layer:
        fiber[int(row["iy"]), int(row["iz"])] = (
            1.0 if int(row["phase_code"]) == 2 else 0.0
        )
    spectrum = np.fft.fft2(fiber)
    correlation = np.fft.ifft2(spectrum * np.conjugate(spectrum)).real
    correlation /= float(fiber.size)
    return np.fft.fftshift(correlation).reshape(-1)


def _tabular_matrix(rows: list[dict[str, Any]]) -> np.ndarray:
    return np.asarray(
        [[float(row[name]) for name in TABULAR_FEATURES] for row in rows],
        dtype=float,
    )


def _two_point_matrix(rows: list[dict[str, Any]]) -> np.ndarray:
    if not rows:
        return np.empty((0, 0), dtype=float)
    return np.vstack([np.load(Path(row["two_point_feature_path"])) for row in rows])


def _loocv_predictions(
    x: np.ndarray,
    y: np.ndarray,
    *,
    model_name: str,
    feature_view: str,
) -> np.ndarray:
    predictions = np.empty_like(y, dtype=float)
    for train_index, test_index in LeaveOneOut().split(x):
        estimator = _make_estimator(
            model_name,
            feature_view,
            sample_count=len(train_index),
            feature_count=x.shape[1],
        )
        estimator.fit(x[train_index], y[train_index])
        predictions[test_index] = estimator.predict(x[test_index])
    return predictions


def _make_estimator(
    model_name: str,
    feature_view: str,
    *,
    sample_count: int,
    feature_count: int,
) -> Any:
    if model_name == "mean":
        regressor: Any = DummyRegressor(strategy="mean")
    elif model_name == "ridge":
        regressor = Ridge(alpha=1.0)
    elif model_name == "random_forest":
        regressor = RandomForestRegressor(
            n_estimators=300,
            max_depth=3,
            min_samples_leaf=1,
            random_state=20260724,
        )
    elif model_name == "gradient_boosting":
        regressor = GradientBoostingRegressor(
            learning_rate=0.05,
            n_estimators=250,
            max_depth=2,
            random_state=20260724,
        )
    elif model_name == "mlp":
        regressor = MLPRegressor(
            hidden_layer_sizes=(16, 8),
            solver="lbfgs",
            alpha=1.0e-3,
            max_iter=5000,
            random_state=20260724,
        )
    else:
        raise ValueError(f"Unsupported model: {model_name}")

    steps: list[tuple[str, Any]] = []
    if feature_view == "two_point_pca":
        steps.append(("scaler", StandardScaler()))
        components = max(1, min(5, sample_count - 1, feature_count))
        steps.append(("pca", PCA(n_components=components)))
    elif feature_view == "engineering_tabular":
        if model_name in {"ridge", "mlp"}:
            steps.append(("scaler", StandardScaler()))
    else:
        raise ValueError(f"Unsupported feature view: {feature_view}")
    steps.append(("model", regressor))
    return Pipeline(steps)


def _metrics(truth: np.ndarray, prediction: np.ndarray) -> dict[str, Any]:
    if len(truth) == 0:
        return {
            "sample_count": 0,
            "mae": None,
            "rmse": None,
            "r2": None,
            "mape_percent": None,
            "max_absolute_percentage_error": None,
        }
    percentage = np.abs((prediction - truth) / np.maximum(np.abs(truth), 1.0e-12))
    return {
        "sample_count": int(len(truth)),
        "mae": float(mean_absolute_error(truth, prediction)),
        "rmse": float(mean_squared_error(truth, prediction) ** 0.5),
        "r2": (
            float(r2_score(truth, prediction))
            if len(truth) >= 2 and float(np.var(truth)) > 0.0
            else None
        ),
        "mape_percent": float(np.mean(percentage) * 100.0),
        "max_absolute_percentage_error": float(np.max(percentage) * 100.0),
    }


def _prediction_records(
    rows: list[dict[str, Any]],
    target: str,
    feature_view: str,
    model_name: str,
    protocol: str,
    truth: np.ndarray,
    prediction: np.ndarray,
) -> list[dict[str, Any]]:
    return [
        {
            "sample_id": row["sample_id"],
            "split": row["split"],
            "target": target,
            "feature_view": feature_view,
            "model": model_name,
            "protocol": protocol,
            "truth": float(actual),
            "prediction": float(predicted),
            "error": float(predicted - actual),
            "absolute_percentage_error": float(
                abs(predicted - actual) / max(abs(actual), 1.0e-12) * 100.0
            ),
        }
        for row, actual, predicted in zip(rows, truth, prediction)
    ]


def _predict_selected_external(
    training_rows: list[dict[str, Any]],
    external_rows: list[dict[str, Any]],
    external_matrices: dict[str, np.ndarray],
    selected: dict[str, dict[str, Any]],
    models: dict[str, Any],
    *,
    target_vf: float,
) -> dict[str, Any]:
    if not external_rows:
        return {"status": "no_quality_gated_external_samples"}
    index = min(
        range(len(external_rows)),
        key=lambda item: abs(float(external_rows[item]["target_vf"]) - target_vf),
    )
    row = external_rows[index]
    raw_prediction: dict[str, float] = {}
    truth: dict[str, float] = {}
    for target in ENGINEERING_CONSTANT_KEYS:
        view = selected[target]["feature_view"]
        estimator = models[target]["estimator"]
        raw_prediction[target] = float(
            estimator.predict(external_matrices[view][[index]])[0]
        )
        truth[target] = float(row[target])
    training_reference = {
        key: float(np.mean([float(item[key]) for item in training_rows]))
        for key in ENGINEERING_CONSTANT_KEYS
    }
    training_bounds = {
        key: (
            float(min(float(item[key]) for item in training_rows)),
            float(max(float(item[key]) for item in training_rows)),
        )
        for key in ENGINEERING_CONSTANT_KEYS
    }
    projected, projection = _project_material_constants(
        raw_prediction,
        training_reference=training_reference,
        training_bounds=training_bounds,
    )
    comparison = {
        key: {
            "truth": truth[key],
            "prediction": projected[key],
            "relative_error_percent": (
                (projected[key] - truth[key]) / truth[key] * 100.0
            ),
        }
        for key in ENGINEERING_CONSTANT_KEYS
    }
    return {
        "status": "predicted",
        "sample_id": row["sample_id"],
        "split": row["split"],
        "target_vf": float(row["target_vf"]),
        "actual_vf": float(row["actual_vf"]),
        "fiber_count": int(row["fiber_count"]),
        "raw_predicted_engineering_constants": raw_prediction,
        "projected_engineering_constants": projected,
        "rve_truth_engineering_constants": truth,
        "projection": projection,
        "comparison": comparison,
        "claim_boundary": (
            "This external sample checks transfer from 4/9-fiber training arrays "
            "to an unseen 16-fiber regular array. The RVE truth is a numerical "
            "reference, not experimental validation."
        ),
    }


def _project_material_constants(
    prediction: dict[str, float],
    *,
    training_reference: dict[str, float],
    training_bounds: dict[str, tuple[float, float]],
) -> tuple[dict[str, float], dict[str, Any]]:
    candidate = dict(prediction)
    clipped: list[str] = []
    for key in ("E1", "E2", "E3", "G12", "G13", "G23"):
        lower = max(1.0e-9, 0.25 * training_bounds[key][0])
        upper = 4.0 * training_bounds[key][1]
        value = float(np.clip(candidate[key], lower, upper))
        if not math.isclose(value, candidate[key]):
            clipped.append(key)
        candidate[key] = value
    for key in ("nu12", "nu13", "nu23"):
        value = float(np.clip(candidate[key], -0.45, 0.45))
        if not math.isclose(value, candidate[key]):
            clipped.append(key)
        candidate[key] = value
    try:
        orthotropic_stiffness_from_engineering_constants(**candidate)
        return candidate, {
            "positive_definite": True,
            "blend_with_training_mean": 0.0,
            "clipped_keys": clipped,
            "external_truth_used_for_projection": False,
        }
    except HomogenizationDataError:
        pass
    for reference_weight in np.linspace(0.1, 1.0, 10):
        blended = {
            key: (
                (1.0 - float(reference_weight)) * candidate[key]
                + float(reference_weight) * training_reference[key]
            )
            for key in ENGINEERING_CONSTANT_KEYS
        }
        try:
            orthotropic_stiffness_from_engineering_constants(**blended)
            return blended, {
                "positive_definite": True,
                "blend_with_training_mean": float(reference_weight),
                "clipped_keys": clipped,
                "external_truth_used_for_projection": False,
                "warning": (
                    "The independently predicted engineering constants required "
                    "a feasibility projection before Abaqus mapping."
                ),
            }
        except HomogenizationDataError:
            continue
    raise HomogenizationDataError(
        "Could not project surrogate engineering constants to a positive-definite card."
    )


def _run_plate_validation_pair(
    root: Path,
    config: RVEPilotConfig,
    unseen: dict[str, Any],
) -> dict[str, Any]:
    validation_root = _versioned_validation_dir(root)
    validation_root.mkdir(exist_ok=True)
    cases = {
        "surrogate_prediction": unseen["projected_engineering_constants"],
        "rve_truth": unseen["rve_truth_engineering_constants"],
    }
    case_results: dict[str, Any] = {}
    for case_name, properties in cases.items():
        case_dir = validation_root / case_name
        (case_dir / "abaqus").mkdir(parents=True, exist_ok=True)
        plate_config = CompositePlateConfig(
            name=f"{unseen['sample_id']}_{case_name}",
            output_dir=case_dir,
            length=120.0,
            width=40.0,
            thickness=2.0,
            hole_radius=5.0,
            applied_strain=0.003,
            mesh_size=2.0,
            cpus=config.cpus,
            abaqus_bat=config.abaqus_bat,
            smapython=config.smapython,
            run_abaqus=True,
            submit_job=True,
        )
        card = case_dir / "effective_orthotropic_material.inp"
        build_script = case_dir / "build_plate_with_hole.py"
        post_script = case_dir / "extract_plate_results.py"
        write_material_card(card, properties)
        write_abaqus_build_script(
            build_script,
            plate_config,
            properties,
            case_dir,
        )
        write_odb_postprocess_script(post_script, plate_config, case_dir)
        status = run_abaqus_build(
            plate_config,
            build_script,
            post_script,
            case_dir,
        )
        summary_path = case_dir / "plate_odb_summary.json"
        summary: dict[str, Any] = {}
        summary_error = ""
        if summary_path.exists():
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                summary_error = f"invalid plate summary JSON: {exc}"
        case_results[case_name] = {
            "status": status,
            "properties": properties,
            "run_dir": str(case_dir),
            "summary": summary,
            "summary_error": summary_error,
        }
    comparison: dict[str, Any] = {}
    predicted_summary = case_results["surrogate_prediction"]["summary"]
    truth_summary = case_results["rve_truth"]["summary"]
    for key in (
        "max_mises_near_hole_mpa",
        "max_mises_mpa",
        "max_axial_displacement",
        "max_displacement",
        "reaction_force_x_magnitude",
    ):
        predicted_value = _optional_float(predicted_summary.get(key))
        truth_value = _optional_float(truth_summary.get(key))
        comparison[key] = {
            "surrogate": predicted_value,
            "rve_truth": truth_value,
            "relative_error_percent": (
                (predicted_value - truth_value) / truth_value * 100.0
                if predicted_value is not None and truth_value not in (None, 0.0)
                else None
            ),
        }
    statuses = [item["status"] for item in case_results.values()]
    return {
        "status": (
            "completed"
            if all(status == "abaqus_completed" for status in statuses)
            else "incomplete"
        ),
        "sample_id": unseen["sample_id"],
        "validation_root": str(validation_root),
        "cases": case_results,
        "comparison": comparison,
        "interpretation": (
            "This comparison tests numerical propagation through the surrogate "
            "material card and the same 3D plate model. It is not independent "
            "experimental validation."
        ),
    }


def _versioned_validation_dir(root: Path) -> Path:
    base = root / "plate_validation"
    if not base.exists() or not any(base.iterdir()):
        return base
    suffix = 2
    while (root / f"plate_validation_v{suffix}").exists():
        suffix += 1
    return root / f"plate_validation_v{suffix}"


def _plot_selected_predictions(
    path: Path,
    predictions: list[dict[str, Any]],
    selected: dict[str, dict[str, Any]],
    targets: Iterable[str],
) -> None:
    target_list = list(targets)
    fig, axes = plt.subplots(1, len(target_list), figsize=(13.5, 4.2))
    for axis, target in zip(np.atleast_1d(axes), target_list):
        choice = selected[target]
        subset = [
            row
            for row in predictions
            if row["target"] == target
            and row["feature_view"] == choice["feature_view"]
            and row["model"] == choice["model"]
        ]
        for protocol, marker, color, label in (
            ("loocv_training_4_and_9_fibers", "o", "#2667ff", "LOOCV"),
            ("external_unseen_16_fibers", "s", "#ef8a17", "external 16 fibers"),
        ):
            selected_rows = [row for row in subset if row["protocol"] == protocol]
            if selected_rows:
                axis.scatter(
                    [float(row["truth"]) for row in selected_rows],
                    [float(row["prediction"]) for row in selected_rows],
                    marker=marker,
                    color=color,
                    label=label,
                    alpha=0.85,
                )
        values = [float(row[key]) for row in subset for key in ("truth", "prediction")]
        if values:
            low, high = min(values), max(values)
            pad = max((high - low) * 0.08, max(abs(low), abs(high), 1.0) * 0.02)
            axis.plot([low - pad, high + pad], [low - pad, high + pad], "k--", lw=1)
        axis.set_title(f"{target}: {choice['model']} / {choice['feature_view']}")
        axis.set_xlabel("FE truth (MPa)")
        axis.set_ylabel("ML prediction (MPa)")
        axis.grid(alpha=0.25)
        axis.legend(fontsize=8)
    fig.suptitle("Selected small-sample surrogate: prediction vs FE truth")
    fig.tight_layout()
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def _initial_report(plan: dict[str, Any]) -> str:
    samples = plan.get("samples", [])
    return f"""# Pathan 2019 方法对照：3D RVE 小样本弹性先导研究

## 研究边界

本研究计划包含 {len(samples)} 个规则阵列三维 RVE。它用于验证“严格周期边界 Abaqus 标签 -> 微结构描述 -> 机器学习代理模型 -> 工程材料卡”的本地闭环，不宣称复现 Pathan 等人 2019 年的 1800 个二维随机弹塑性 SVE 数据集。

## 分组

- 训练组：4 根与 9 根纤维规则阵列。
- 外部测试组：训练阶段不可见的 16 根纤维规则阵列。
- 组分材料：纤维 30 GPa、泊松比 0.2；基体 3 GPa、泊松比 0.3。
- 核心目标：E2、E3、G23；同时训练完整 9 个正交各向异性工程常数供 Abaqus 材料卡映射。
- 质量门：六工况求解、体积平均、刚度正定、互易对称、法向-剪切耦合、周期相图与体积分数误差。

## 文献

Pathan et al. (2019): {PATHAN_2019_URL}
"""


def _final_report(
    root: Path,
    rows: list[dict[str, Any]],
    metrics: dict[str, Any],
    unseen: dict[str, Any],
    plate: dict[str, Any],
    plot_path: Path,
) -> str:
    accepted = [row for row in rows if _as_bool(row["accepted_for_training"])]
    selected_lines = []
    for target in CORE_PATHAN_TARGETS:
        choice = metrics["selected_models"][target]
        loocv = choice["loocv"]
        external = choice["external_regular_array"]
        selected_lines.append(
            "| {target} | {model} | {view} | {loo:.2f}% | {ext:.2f}% |".format(
                target=target,
                model=choice["model"],
                view=choice["feature_view"],
                loo=float(loocv["mape_percent"]),
                ext=float(external["mape_percent"]),
            )
        )
    plate_lines = []
    for key, item in plate.get("comparison", {}).items():
        plate_lines.append(
            f"| {key} | {_fmt(item.get('surrogate'))} | "
            f"{_fmt(item.get('rve_truth'))} | "
            f"{_fmt(item.get('relative_error_percent'))}% |"
        )
    if not plate_lines:
        plate_lines.append("| 未执行 | - | - | - |")
    return f"""# Pathan 2019 方法对照：3D RVE 小样本弹性闭环

## 一句话结论

本轮完成的是可审计的方法可行性验证：{len(accepted)} 个通过质量门的三维规则阵列 RVE 进入数据集，训练只使用 4/9 根纤维样本，16 根纤维样本仅用于外部测试。该结果不能支持“复合材料性能已被准确预测”的生产结论，但已经证明本项目能把 Abaqus 微观有限元标签、微结构特征、机器学习和三维零件验证接成真实闭环。

## 与论文相同和不同的地方

| 维度 | Pathan et al. (2019) | 本先导研究 |
|---|---|---|
| 组分 | 两相、各向同性纤维/基体 | 相同弹性参数，两相 |
| 微结构 | 1800 个二维随机周期 SVE | 12 个三维规则阵列 RVE |
| 单元/物理 | CPE4、平面应变、弹塑性 | 三维体素单元、线弹性 |
| 描述符 | 二点相关函数 + 50 个 PCA 主成分 | 二点相关函数 + 折内 PCA（最多 5 个）及工程白名单特征 |
| 目标 | E22、E33、G23 和横向屈服强度 | E2、E3、G23，外加材料卡所需 9 个弹性常数 |
| 验证 | 嵌套 10 折交叉验证，误差最高约 5% | 8 个训练样本 LOOCV + 4 个未见 16 纤维外部样本 |
| 可下结论 | 论文规模的统计证据 | 仅本地方法和软件闭环可行 |

文献原文入口：{PATHAN_2019_URL}

## 数据质量

- 数据集：`{root / 'pilot_dataset.csv'}`
- 通过先导训练质量门：{len(accepted)}/{len(rows)}
- 生产训练标签：0；尚未完成网格收敛和实验验证。
- 每个样本保留 INP、ODB、六工况体积平均应力/应变、6x6 刚度重构、质量门和相图。

## 核心目标结果

模型依据训练组 LOOCV RMSE 选择，外部 16 纤维结果没有参与选模。

| 目标 | 选中模型 | 特征 | LOOCV MAPE | 外部 MAPE |
|---|---|---|---:|---:|
{chr(10).join(selected_lines)}

![预测与真值]({plot_path.name})

## 未见微结构材料卡

- 样本：{unseen.get('sample_id', 'N/A')}
- 目标/实际纤维体积分数：{_fmt(unseen.get('target_vf'))} / {_fmt(unseen.get('actual_vf'))}
- 纤维数量：{unseen.get('fiber_count', 'N/A')}（训练只见过 4 和 9）
- 正定投影：{unseen.get('projection', {}).get('positive_definite', 'N/A')}
- 投影时训练集均值混合权重：{_fmt(unseen.get('projection', {}).get('blend_with_training_mean'))}

若“训练集均值混合权重”非零，说明独立预测 9 个常数尚不能直接组成物理可接受材料卡；下一阶段应改为预测 Cholesky 参数或能量势函数，从模型结构上保证正定。外部样本 RVE 真值只在预测冻结之后用于评分，没有参与特征、选模或材料卡投影。

## 三维带孔板传播验证

| 指标 | 代理材料卡 | RVE 真值材料卡 | 相对误差 |
|---|---:|---:|---:|
{chr(10).join(plate_lines)}

这两个带孔板模型使用同一网格、载荷与边界条件，因而检验的是“材料代理误差如何传播到零件响应”，不是独立实验验证。

## 面试时应如何表述

“我实现了一个复合材料 FE-ML 小样本闭环：用 Abaqus 严格周期位移方程跑六个宏观应变工况，通过 IVOL 体积平均重构 6x6 刚度并设置对称性、正定性和耦合质量门；再用二点相关函数/PCA 与工程特征训练 RF、MLP、GBR 等基线，以 LOOCV 选模，并在未参与训练的 16 纤维规则阵列上做外部测试。最后把预测的 9 个工程常数做物理可行性检查并映射到三维带孔板，与 RVE 真值材料卡比较零件响应。当前 12 个样本只证明方法与软件闭环，不能冒充论文复现或工业精度。”

## 下一阶段

1. 复现论文的二维随机周期微结构生成与 2PC/PCA 数据管线。
2. 引入基体弹塑性并按 0.2% 塑性应变提取横向屈服强度。
3. 扩展至至少数百个独立随机 SVE，执行嵌套交叉验证和学习曲线。
4. 做 RVE 网格与尺寸收敛，再用公开实验数据或自有试验校准。
5. 对碳纤维采用横观各向同性纤维，而不是用各向同性高模量近似。
"""


def _validate_config(config: RVEPilotConfig) -> None:
    if not config.training_fiber_counts:
        raise ValueError("At least one training fiber count is required.")
    if len(config.training_fiber_counts) * len(config.training_volume_fractions) < 4:
        raise ValueError("The training plan must contain at least four samples.")
    if config.external_fiber_count in config.training_fiber_counts:
        raise ValueError("The external fiber count must be unseen during training.")
    for value in (
        *config.training_volume_fractions,
        *config.external_volume_fractions,
    ):
        if not 0.0 < float(value) < 0.75:
            raise ValueError("Volume fractions must lie between 0 and 0.75.")
    if min(config.micro_nx, config.micro_ny, config.micro_nz) < 2:
        raise ValueError("Every RVE voxel dimension must be at least two.")


def _config_from_payload(payload: dict[str, Any]) -> RVEPilotConfig:
    converted = dict(payload)
    converted["output_dir"] = Path(converted["output_dir"])
    converted["abaqus_bat"] = Path(converted["abaqus_bat"])
    converted["smapython"] = Path(converted["smapython"])
    converted["training_fiber_counts"] = tuple(
        int(value) for value in converted["training_fiber_counts"]
    )
    converted["training_volume_fractions"] = tuple(
        float(value) for value in converted["training_volume_fractions"]
    )
    converted["external_volume_fractions"] = tuple(
        float(value) for value in converted["external_volume_fractions"]
    )
    return RVEPilotConfig(**converted)


def _load_plan_config(root: Path) -> RVEPilotConfig:
    plan = json.loads((root / "pilot_plan.json").read_text(encoding="utf-8"))
    return _config_from_payload(plan["config"])


def _run_result(root: Path, result: dict[str, Any]) -> RVEPilotRun:
    return RVEPilotRun(
        run_dir=root,
        plan_path=root / "pilot_plan.json",
        dataset_path=root / "pilot_dataset.csv",
        metrics_path=root / "model_metrics.json",
        predictions_path=root / "model_predictions.csv",
        report_path=root / "pathan_method_comparison_cn.md",
        result=result,
    )


def _unique_dir(root: Path, name: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = "".join(
        char if char.isalnum() or char in "-_" else "_" for char in name
    )
    candidate = root / f"{stamp}_{safe_name}"
    suffix = 2
    while candidate.exists():
        candidate = root / f"{stamp}_{safe_name}_{suffix}"
        suffix += 1
    return candidate


def _json_ready(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    return value


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(_json_ready(payload), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        _replace_with_retry(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    if not rows:
        temp.write_text("", encoding="utf-8")
        _replace_with_retry(temp, path)
        return
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    try:
        with temp.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        _replace_with_retry(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _replace_with_retry(source: Path, target: Path) -> None:
    last_error: PermissionError | None = None
    for _ in range(20):
        try:
            source.replace(target)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(0.025)
    assert last_error is not None
    raise last_error


def _as_bool(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes"}


def _optional_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt(value: Any) -> str:
    number = _optional_float(value)
    return f"{number:.6g}" if number is not None else "N/A"
