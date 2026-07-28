from __future__ import annotations

import csv
import json
from pathlib import Path

import material_ai_workbench.sve_plate_propagation as propagation
from material_ai_workbench.rve_homogenization import ENGINEERING_CONSTANT_KEYS
from material_ai_workbench.sve_plate_propagation import (
    ACTION_RUN_REMAINING,
    SVEPlatePropagationConfig,
    create_sve_plate_propagation,
    run_sve_plate_propagation,
    start_sve_plate_propagation_action,
    wait_for_sve_plate_propagation_task,
)


def _properties(scale: float = 1.0) -> dict[str, float]:
    return {
        "E1": 70_000.0 * scale,
        "E2": 7_200.0 * scale,
        "E3": 7_100.0 * scale,
        "G12": 2_600.0 * scale,
        "G13": 2_650.0 * scale,
        "G23": 2_400.0 * scale,
        "nu12": 0.29,
        "nu13": 0.29,
        "nu23": 0.46,
    }


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _parameter_study(tmp_path: Path) -> Path:
    root = tmp_path / "parameter_study"
    root.mkdir()
    (root / "sve_parameter_plan.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "study_id": "parameter_study",
                "samples": [],
            }
        ),
        encoding="utf-8",
    )
    (root / "sve_parameter_result.json").write_text(
        json.dumps({"parameter_surrogate_verified": True}),
        encoding="utf-8",
    )
    dataset_rows: list[dict[str, object]] = []
    for index, scale in enumerate((0.90, 0.95, 1.05, 1.10), start=1):
        dataset_rows.append(
            {
                "sample_id": f"train_{index}",
                "split_role": "train",
                **_properties(scale),
            }
        )
    for index, scale in enumerate((1.00, 1.02), start=1):
        dataset_rows.append(
            {
                "sample_id": f"challenge_{index}",
                "split_role": "challenge",
                **_properties(scale),
            }
        )
    _write_csv(root / "sve_parameter_dataset.csv", dataset_rows)
    prediction_rows: list[dict[str, object]] = []
    for index, scale in enumerate((1.00, 1.02), start=1):
        truth = _properties(scale)
        for target in ENGINEERING_CONSTANT_KEYS:
            value = truth[target]
            predicted = value * (1.02 if target.startswith(("E", "G")) else 1.01)
            prediction_rows.append(
                {
                    "sample_id": f"challenge_{index}",
                    "design_point_id": "challenge_01",
                    "target": target,
                    "truth": value,
                    "prediction": predicted,
                }
            )
    _write_csv(root / "unseen_parameter_predictions.csv", prediction_rows)
    return root


def _fake_abaqus(
    config: object,
    build_script: Path,
    post_script: Path,
    run_dir: Path,
) -> str:
    is_surrogate = "surrogate_prediction" in config.name
    factor = 1.05 if is_surrogate else 1.0
    summary = {
        "max_mises_near_hole_mpa": 300.0 * factor,
        "max_mises_mpa": 315.0 * factor,
        "max_axial_displacement": 0.36,
        "max_displacement": 0.36,
        "reaction_force_x_magnitude": 1000.0 * (1.03 if is_surrogate else 1.0),
    }
    (run_dir / "plate_odb_summary.json").write_text(
        json.dumps(summary),
        encoding="utf-8",
    )
    return "abaqus_completed"


def _config(tmp_path: Path) -> SVEPlatePropagationConfig:
    return SVEPlatePropagationConfig(
        parameter_study_dir=_parameter_study(tmp_path),
        output_dir=tmp_path / "propagations",
    )


def test_create_and_run_paired_plate_propagation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(propagation, "run_abaqus_build", _fake_abaqus)
    run = create_sve_plate_propagation(_config(tmp_path))
    assert run.total_cases == 4
    assert run.remaining_count == 4
    assert all(Path(case["material_card"]).is_file() for case in run.cases)

    completed = run_sve_plate_propagation(run.run_dir)
    assert completed.completed_count == 4
    assert completed.result["plate_propagation_verified"]
    assert completed.result["maximum_stress_relative_error_percent"] == 5.0
    assert completed.result["maximum_reaction_relative_error_percent"] == 3.0
    assert completed.comparison_path.is_file()
    assert completed.plot_path.is_file()
    assert completed.report_path.is_file()


def test_plate_propagation_is_resumable(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(propagation, "run_abaqus_build", _fake_abaqus)
    run = create_sve_plate_propagation(_config(tmp_path))
    partial = run_sve_plate_propagation(
        run.run_dir,
        max_cases=1,
        analyze=False,
    )
    assert partial.completed_count == 1
    assert partial.remaining_count == 3

    completed = run_sve_plate_propagation(partial.run_dir)
    assert completed.completed_count == 4
    assert completed.result["status"] == "validated"


def test_plate_propagation_background_action(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(propagation, "run_abaqus_build", _fake_abaqus)
    run = create_sve_plate_propagation(_config(tmp_path))
    start_sve_plate_propagation_action(
        run.run_dir,
        ACTION_RUN_REMAINING,
    )
    state = wait_for_sve_plate_propagation_task(
        run.run_dir,
        timeout_seconds=15.0,
    )
    assert state["status"] == "completed"
