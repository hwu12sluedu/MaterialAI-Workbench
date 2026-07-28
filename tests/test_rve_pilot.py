import csv
import json
from pathlib import Path

import numpy as np
import pytest

import material_ai_workbench.rve_pilot as rve_pilot_module
from material_ai_workbench.rve_pilot import (
    ENGINEERING_CONSTANT_KEYS,
    MODEL_NAMES,
    RVEPilotConfig,
    analyze_rve_elastic_pilot,
    create_rve_elastic_pilot_plan,
)


def test_rve_pilot_plan_separates_training_and_external_geometry(tmp_path):
    result = create_rve_elastic_pilot_plan(
        RVEPilotConfig(
            output_dir=tmp_path,
            run_plate_validation=False,
        )
    )

    samples = result.result["samples"]
    training = [row for row in samples if row["split"] == "training"]
    external = [row for row in samples if row["split"] == "external_regular_array"]

    assert len(training) == 8
    assert len(external) == 4
    assert {row["fiber_count"] for row in training} == {4, 9}
    assert {row["fiber_count"] for row in external} == {16}
    assert result.result["study_type"] == "small_sample_method_validation"


@pytest.mark.filterwarnings("ignore::sklearn.exceptions.ConvergenceWarning")
def test_rve_pilot_analysis_uses_loocv_and_unseen_external_set(
    tmp_path,
    monkeypatch,
):
    production_factory = rve_pilot_module._make_estimator

    def lightweight_factory(*args, **kwargs):
        estimator = production_factory(*args, **kwargs)
        model = estimator.named_steps["model"]
        if hasattr(model, "n_estimators"):
            model.set_params(n_estimators=8)
        if model.__class__.__name__ == "MLPRegressor":
            model.set_params(hidden_layer_sizes=(4,), max_iter=500)
        return estimator

    monkeypatch.setattr(
        rve_pilot_module,
        "_make_estimator",
        lightweight_factory,
    )
    created = create_rve_elastic_pilot_plan(
        RVEPilotConfig(
            output_dir=tmp_path,
            run_plate_validation=False,
        )
    )
    rows = _synthetic_quality_gated_rows(created.run_dir)
    _write_rows(created.dataset_path, rows)

    result = analyze_rve_elastic_pilot(
        created.run_dir,
        run_plate_validation=False,
    )

    metrics = json.loads(result.metrics_path.read_text(encoding="utf-8"))
    assert metrics["training_sample_count"] == 8
    assert metrics["external_sample_count"] == 4
    assert set(metrics["models"]) == set(MODEL_NAMES)
    assert {row["protocol"] for row in metrics["all_metrics"]} == {
        "loocv_training_4_and_9_fibers",
        "external_unseen_16_fibers",
    }

    unseen = json.loads(
        (created.run_dir / "unseen_material_prediction.json").read_text(
            encoding="utf-8"
        )
    )
    assert unseen["fiber_count"] == 16
    assert unseen["projection"]["positive_definite"] is True
    assert unseen["projection"]["external_truth_used_for_projection"] is False
    assert set(unseen["projected_engineering_constants"]) == set(
        ENGINEERING_CONSTANT_KEYS
    )
    assert "不能支持“复合材料性能已被准确预测”" in result.report_path.read_text(
        encoding="utf-8"
    )
    assert "not a reproduction" in (created.run_dir / "pilot_plan.json").read_text(
        encoding="utf-8"
    )


def _synthetic_quality_gated_rows(root: Path) -> list[dict[str, object]]:
    plan = json.loads((root / "pilot_plan.json").read_text(encoding="utf-8"))
    rows = []
    for sample in plan["samples"]:
        vf = float(sample["target_vf"])
        count = int(sample["fiber_count"])
        feature = np.asarray(
            [
                vf,
                vf**2,
                count / 16.0,
                vf * count / 16.0,
                np.sin(vf),
                np.cos(vf),
                1.0 - vf,
                vf**3,
            ],
            dtype=float,
        )
        feature_path = root / "two_point_features" / f"{sample['sample_id']}.npy"
        np.save(feature_path, feature)
        e1 = 3_000.0 * (1.0 - vf) + 30_000.0 * vf
        e2 = 3_000.0 * (1.0 + 1.6 * vf)
        e3 = e2 * (1.0 + 0.002 * count)
        g12 = 1_200.0 * (1.0 + 1.2 * vf)
        g13 = g12 * 1.01
        g23 = 1_150.0 * (1.0 + 1.0 * vf)
        rows.append(
            {
                "sample_id": sample["sample_id"],
                "split": sample["split"],
                "accepted_for_training": True,
                "solver_status": "completed",
                "target_vf": vf,
                "actual_vf": vf,
                "fiber_count": count,
                "fiber_radius_normalized": (vf / (np.pi * count * 2.2)) ** 0.5,
                "fiber_e_mpa": 30_000.0,
                "fiber_nu": 0.2,
                "matrix_e_mpa": 3_000.0,
                "matrix_nu": 0.3,
                "fiber_diameter_cells": 4.0,
                "phase_mismatch_ratio": 0.0,
                "symmetry_error_ratio": 0.0,
                "normal_shear_coupling_ratio": 0.0,
                "two_point_feature_path": str(feature_path),
                "workflow_run_dir": str(root / "synthetic"),
                "E1": e1,
                "E2": e2,
                "E3": e3,
                "nu12": 0.28 - 0.03 * vf,
                "nu13": 0.27 - 0.02 * vf,
                "nu23": 0.30 - 0.01 * vf,
                "G12": g12,
                "G13": g13,
                "G23": g23,
            }
        )
    return rows


def _write_rows(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
