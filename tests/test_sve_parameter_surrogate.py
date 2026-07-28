from __future__ import annotations

import json
from pathlib import Path

import pytest

import material_ai_workbench.sve_parameter_surrogate as parameter
from material_ai_workbench.periodic_sve_abaqus import (
    load_periodic_sve_abaqus_run,
)
from material_ai_workbench.sve_parameter_surrogate import (
    SVEParameterStudyConfig,
    create_sve_parameter_study,
    load_sve_parameter_study,
    run_sve_parameter_study,
    start_sve_parameter_action,
    wait_for_sve_parameter_task,
)


def _external_evidence(tmp_path: Path) -> Path:
    path = tmp_path / "external_validation_result.json"
    path.write_text(
        json.dumps(
            {
                "external_validation_verified": True,
                "benchmark_id": "unit_test_benchmark",
            }
        ),
        encoding="utf-8",
    )
    return path


def _config(tmp_path: Path) -> SVEParameterStudyConfig:
    return SVEParameterStudyConfig(
        external_validation_result=_external_evidence(tmp_path),
        output_dir=tmp_path / "parameter_studies",
        design_point_count=4,
        realizations_per_point=2,
        challenge_realizations=1,
        transverse_elements=16,
        raster_size=32,
        cpus=1,
        minimum_targets_beating_mean_baseline=1,
        challenge_modulus_relative_error_tolerance_percent=100.0,
        challenge_poisson_absolute_error_tolerance=1.0,
    )


def _fake_solve(run_dir: Path | str, *, force: bool = False):
    run = load_periodic_sve_abaqus_run(run_dir)
    manifest = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    config = manifest["effective_composite_config"]
    phase = run.summary["phase_quality"]
    vf = float(phase["solver_raster_vf"])
    fiber_e = float(config["fiber_e"])
    matrix_e = float(config["matrix_e"])
    fiber_nu = float(config["fiber_nu"])
    matrix_nu = float(config["matrix_nu"])
    longitudinal_e = vf * fiber_e + (1.0 - vf) * matrix_e
    transverse_e = 1.0 / (vf / fiber_e + (1.0 - vf) / matrix_e)
    fiber_g = fiber_e / (2.0 * (1.0 + fiber_nu))
    matrix_g = matrix_e / (2.0 * (1.0 + matrix_nu))
    longitudinal_g = 1.0 / (vf / fiber_g + (1.0 - vf) / matrix_g)
    transverse_g = 0.92 * longitudinal_g
    poisson = vf * fiber_nu + (1.0 - vf) * matrix_nu
    summary = dict(run.summary)
    gates = dict(summary["quality_gates"])
    gates.update(
        {
            "six_jobs_completed": True,
            "constitutive_material_card_ready": True,
            "pilot_training_label_ready": True,
        }
    )
    summary.update(
        {
            "status": "completed_label_ready",
            "abaqus_labels_available": True,
            "quality_gates": gates,
            "homogenized_properties": {
                "E1": longitudinal_e,
                "E2": transverse_e,
                "E3": transverse_e * 1.01,
                "G12": longitudinal_g,
                "G13": longitudinal_g * 1.01,
                "G23": transverse_g,
                "nu12": poisson,
                "nu13": poisson * 1.01,
                "nu23": min(0.48, poisson * 1.35),
            },
        }
    )
    run.summary_path.write_text(
        json.dumps(summary, indent=2),
        encoding="utf-8",
    )
    return load_periodic_sve_abaqus_run(run_dir)


def test_create_parameter_study_keeps_challenge_group_isolated(
    tmp_path: Path,
) -> None:
    study = create_sve_parameter_study(_config(tmp_path))

    assert study.total_samples == 9
    training_groups = {
        row["design_point_id"]
        for row in study.samples
        if row["split_role"] == "train"
    }
    challenge_groups = {
        row["design_point_id"]
        for row in study.samples
        if row["split_role"] == "challenge"
    }
    assert len(training_groups) == 4
    assert challenge_groups == {"challenge_01"}
    assert training_groups.isdisjoint(challenge_groups)
    for sample in study.samples:
        run = load_periodic_sve_abaqus_run(sample["run_dir"])
        assert len(list(run.job_dir.glob("micro_rve_pbc_*.inp"))) == 6


def test_run_study_trains_grouped_models_and_opens_challenge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = create_sve_parameter_study(_config(tmp_path))
    monkeypatch.setattr(parameter, "solve_periodic_sve_abaqus", _fake_solve)

    finished = run_sve_parameter_study(study.study_dir)

    assert finished.completed_count == finished.total_samples == 9
    assert finished.result["parameter_surrogate_verified"] is True
    assert finished.result["quality_gates"][
        "training_and_challenge_groups_disjoint"
    ] is True
    assert finished.result["quality_gates"][
        "challenge_excluded_from_model_selection"
    ] is True
    assert finished.result["targets_beating_grouped_mean_baseline"] >= 1
    assert finished.dataset_path.is_file()
    assert finished.challenge_path.is_file()
    assert finished.learning_curve_path.is_file()
    assert len(list((finished.study_dir / "models").glob("*.pkl"))) == 9


def test_parameter_study_is_resumable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = create_sve_parameter_study(_config(tmp_path))
    monkeypatch.setattr(parameter, "solve_periodic_sve_abaqus", _fake_solve)

    partial = run_sve_parameter_study(
        study.study_dir,
        max_samples=1,
        analyze=False,
    )
    resumed = run_sve_parameter_study(partial.study_dir)

    assert partial.completed_count == 1
    assert resumed.completed_count == resumed.total_samples


def test_background_parameter_action_persists_terminal_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = create_sve_parameter_study(_config(tmp_path))

    def fake_run(study_dir, *, max_samples=None, analyze=True):
        assert max_samples == 1
        assert analyze is False
        return load_sve_parameter_study(study_dir)

    monkeypatch.setattr(parameter, "run_sve_parameter_study", fake_run)
    queued = start_sve_parameter_action(study.study_dir, parameter.ACTION_RUN_NEXT)
    final = wait_for_sve_parameter_task(study.study_dir, timeout_seconds=3.0)

    assert queued["status"] == "queued"
    assert final["status"] == "completed"
