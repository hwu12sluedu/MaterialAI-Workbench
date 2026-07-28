from __future__ import annotations

import json
from pathlib import Path

import pytest

import material_ai_workbench.periodic_sve_statistics as statistics
from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
)
from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    load_periodic_sve_abaqus_run,
    prepare_periodic_sve_abaqus,
)
from material_ai_workbench.periodic_sve_statistics import (
    SVEStatisticalConfig,
    create_sve_statistical_study,
    load_sve_statistical_study,
    run_sve_statistical_study,
    start_sve_statistical_action,
    wait_for_sve_statistical_task,
)


def _source_and_evidence(tmp_path: Path) -> tuple[Path, Path]:
    source = generate_periodic_sve(
        PeriodicSVEConfig(
            name="statistics_source",
            output_dir=tmp_path / "sves",
            target_vf=0.22,
            fiber_count=5,
            raster_size=32,
            random_seed=72,
            minimum_gap=0.001,
        )
    ).run_dir
    promoted = prepare_periodic_sve_abaqus(
        PeriodicSVEAbaqusConfig(
            source_sve_dir=source,
            output_dir=tmp_path / "reference_runs",
            transverse_elements=16,
            cpus=1,
        )
    )
    evidence_dir = tmp_path / "mesh_evidence"
    evidence_dir.mkdir()
    (evidence_dir / "mesh_convergence_plan.json").write_text(
        json.dumps(
            {
                "study_id": "test_mesh_convergence",
                "source_sve_dir": str(source),
                "config": {
                    "extrusion_elements": 2,
                    "macro_strain": 0.001,
                    "fiber_e": 230_000.0,
                    "fiber_nu": 0.20,
                    "matrix_e": 3_500.0,
                    "matrix_nu": 0.35,
                },
            }
        ),
        encoding="utf-8",
    )
    evidence_path = evidence_dir / "mesh_convergence_result.json"
    evidence_path.write_text(
        json.dumps(
            {
                "study_id": "test_mesh_convergence",
                "mesh_convergence_verified": True,
                "finest_resolution": 16,
                "promoted_run_dir": str(promoted.run_dir),
            }
        ),
        encoding="utf-8",
    )
    return source, evidence_path


def _config(source: Path, evidence: Path) -> SVEStatisticalConfig:
    return SVEStatisticalConfig(
        source_sve_dir=source,
        mesh_convergence_result=evidence,
        random_seeds=(101, 102, 103, 104, 105),
        cpus=1,
        minimum_samples=5,
        modulus_relative_ci_tolerance_percent=10.0,
        poisson_absolute_ci_tolerance=0.02,
        volume_fraction_absolute_ci_tolerance=0.05,
    )


def _fake_solve(run_dir: Path | str, *, force: bool = False):
    run = load_periodic_sve_abaqus_run(run_dir)
    manifest = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    layout = json.loads(Path(manifest["source_layout"]).read_text(encoding="utf-8"))
    seed = int(layout["config"]["random_seed"])
    perturbation = ((seed % 5) - 2) * 0.002
    properties = {
        "E1": 70_000.0 * (1.0 + perturbation),
        "E2": 8_000.0 * (1.0 + perturbation),
        "E3": 7_600.0 * (1.0 + perturbation),
        "nu12": 0.28 + perturbation * 0.1,
        "nu13": 0.29 + perturbation * 0.1,
        "nu23": 0.42 + perturbation * 0.1,
        "G12": 3_200.0 * (1.0 + perturbation),
        "G13": 2_700.0 * (1.0 + perturbation),
        "G23": 2_400.0 * (1.0 + perturbation),
    }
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
            "homogenized_properties": properties,
        }
    )
    run.summary_path.write_text(
        json.dumps(summary, indent=2),
        encoding="utf-8",
    )
    return load_periodic_sve_abaqus_run(run_dir)


def test_create_study_prepares_each_seed(tmp_path: Path) -> None:
    source, evidence = _source_and_evidence(tmp_path)
    study = create_sve_statistical_study(_config(source, evidence))

    assert study.total_samples == 5
    assert study.completed_count == 0
    assert study.remaining_count == 5
    assert [row["random_seed"] for row in study.samples] == [
        101,
        102,
        103,
        104,
        105,
    ]
    for row in study.samples:
        assert row["status"] == "prepared"
        run = load_periodic_sve_abaqus_run(row["run_dir"])
        assert len(list(run.job_dir.glob("micro_rve_pbc_*.inp"))) == 6


def test_run_and_analyze_promotes_all_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, evidence = _source_and_evidence(tmp_path)
    study = create_sve_statistical_study(_config(source, evidence))
    monkeypatch.setattr(statistics, "solve_periodic_sve_abaqus", _fake_solve)

    finished = run_sve_statistical_study(study.study_dir)

    assert finished.completed_count == 5
    assert finished.result["status"] == "converged"
    assert finished.result["statistical_convergence_verified"] is True
    assert finished.report_path.is_file()
    assert finished.plot_path.is_file()
    assert finished.dataset_path.is_file()
    for sample in finished.samples:
        run = load_periodic_sve_abaqus_run(sample["run_dir"])
        gates = run.summary["quality_gates"]
        assert gates["mesh_convergence_verified"] is True
        assert gates["statistical_convergence_verified"] is True
        assert gates["external_validation_available"] is False
        assert gates["production_training_label_ready"] is False


def test_run_next_is_resumable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, evidence = _source_and_evidence(tmp_path)
    study = create_sve_statistical_study(_config(source, evidence))
    monkeypatch.setattr(statistics, "solve_periodic_sve_abaqus", _fake_solve)

    partial = run_sve_statistical_study(
        study.study_dir,
        max_samples=1,
        analyze=False,
    )
    resumed = run_sve_statistical_study(partial.study_dir)

    assert partial.completed_count == 1
    assert partial.remaining_count == 4
    assert resumed.completed_count == 5
    assert resumed.result["statistical_convergence_verified"] is True


def test_failed_confidence_interval_does_not_promote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, evidence = _source_and_evidence(tmp_path)
    config = _config(source, evidence)
    config.modulus_relative_ci_tolerance_percent = 0.01
    study = create_sve_statistical_study(config)
    monkeypatch.setattr(statistics, "solve_periodic_sve_abaqus", _fake_solve)

    finished = run_sve_statistical_study(study.study_dir)

    assert finished.result["status"] == "not_converged"
    assert finished.result["statistical_convergence_verified"] is False
    run = load_periodic_sve_abaqus_run(finished.samples[0]["run_dir"])
    assert run.summary["quality_gates"]["statistical_convergence_verified"] is False


def test_background_action_persists_terminal_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, evidence = _source_and_evidence(tmp_path)
    study = create_sve_statistical_study(_config(source, evidence))

    def fake_run(study_dir, *, max_samples=None, analyze=True):
        assert max_samples == 1
        assert analyze is False
        return load_sve_statistical_study(study_dir)

    monkeypatch.setattr(
        statistics,
        "run_sve_statistical_study",
        fake_run,
    )
    queued = start_sve_statistical_action(
        study.study_dir,
        statistics.ACTION_RUN_NEXT,
    )
    final = wait_for_sve_statistical_task(
        study.study_dir,
        timeout_seconds=2.0,
    )

    assert queued["status"] == "queued"
    assert final["status"] == "completed"
