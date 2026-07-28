from __future__ import annotations

import json
from pathlib import Path

import pytest

import material_ai_workbench.periodic_sve_convergence as convergence
from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
)
from material_ai_workbench.periodic_sve_abaqus import (
    load_periodic_sve_abaqus_run,
)
from material_ai_workbench.periodic_sve_convergence import (
    MeshConvergenceConfig,
    create_mesh_convergence_study,
    load_mesh_convergence_study,
    run_mesh_convergence_study,
    start_mesh_convergence_action,
    wait_for_mesh_convergence_task,
)


def _source_sve(tmp_path: Path) -> Path:
    return generate_periodic_sve(
        PeriodicSVEConfig(
            name="convergence_source",
            output_dir=tmp_path / "sves",
            target_vf=0.22,
            fiber_count=5,
            raster_size=32,
            random_seed=72,
            minimum_gap=0.001,
        )
    ).run_dir


def _config(source: Path) -> MeshConvergenceConfig:
    return MeshConvergenceConfig(
        source_sve_dir=source,
        resolutions=(8, 12, 16),
        cpus=1,
        reuse_completed_runs=False,
        modulus_tolerance_percent=5.0,
        poisson_absolute_tolerance=0.02,
        volume_fraction_tolerance=0.03,
    )


def _fake_solve(run_dir: Path | str, *, force: bool = False):
    run = load_periodic_sve_abaqus_run(run_dir)
    manifest = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    resolution = int(manifest["config"]["transverse_elements"])
    factor = 1.0 + 0.5 / float(resolution**2)
    properties = {
        "E1": 70_000.0 * factor,
        "E2": 8_000.0 * factor,
        "E3": 7_600.0 * factor,
        "nu12": 0.28 + 0.001 / resolution,
        "nu13": 0.29 + 0.001 / resolution,
        "nu23": 0.42 + 0.001 / resolution,
        "G12": 3_200.0 * factor,
        "G13": 2_700.0 * factor,
        "G23": 2_400.0 * factor,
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


def test_create_study_prepares_all_levels(tmp_path: Path) -> None:
    source = _source_sve(tmp_path)
    study = create_mesh_convergence_study(_config(source))

    assert study.total_levels == 3
    assert study.completed_count == 0
    assert study.remaining_count == 3
    assert [row["resolution"] for row in study.levels] == [8, 12, 16]
    assert all(row["status"] == "prepared" for row in study.levels)
    for row in study.levels:
        run = load_periodic_sve_abaqus_run(row["run_dir"])
        assert len(list(run.job_dir.glob("micro_rve_pbc_*.inp"))) == 6


def test_run_and_analyze_promotes_finest_label(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source_sve(tmp_path)
    study = create_mesh_convergence_study(_config(source))
    monkeypatch.setattr(convergence, "solve_periodic_sve_abaqus", _fake_solve)

    finished = run_mesh_convergence_study(study.study_dir)

    assert finished.completed_count == 3
    assert finished.result["status"] == "converged"
    assert finished.result["mesh_convergence_verified"] is True
    assert finished.report_path.is_file()
    assert finished.plot_path.is_file()
    finest = load_periodic_sve_abaqus_run(
        finished.result["promoted_run_dir"]
    )
    assert finest.summary["quality_gates"]["mesh_convergence_verified"] is True
    assert (
        finest.summary["quality_gates"]["production_training_label_ready"]
        is False
    )
    dataset_row = json.loads(
        finest.dataset_row_path.read_text(encoding="utf-8")
    )
    assert dataset_row["mesh_convergence_verified"] is True
    assert dataset_row["external_validation_available"] is False


def test_run_next_is_resumable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source_sve(tmp_path)
    study = create_mesh_convergence_study(_config(source))
    monkeypatch.setattr(convergence, "solve_periodic_sve_abaqus", _fake_solve)

    partial = run_mesh_convergence_study(
        study.study_dir,
        max_levels=1,
        analyze=False,
    )
    resumed = run_mesh_convergence_study(partial.study_dir)

    assert partial.completed_count == 1
    assert partial.remaining_count == 2
    assert resumed.completed_count == 3
    assert resumed.result["mesh_convergence_verified"] is True


def test_background_action_persists_terminal_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source_sve(tmp_path)
    study = create_mesh_convergence_study(_config(source))

    def fake_run(study_dir, *, max_levels=None, analyze=True):
        assert max_levels == 1
        assert analyze is False
        return load_mesh_convergence_study(study_dir)

    monkeypatch.setattr(
        convergence,
        "run_mesh_convergence_study",
        fake_run,
    )
    queued = start_mesh_convergence_action(
        study.study_dir,
        convergence.ACTION_RUN_NEXT,
    )
    final = wait_for_mesh_convergence_task(
        study.study_dir,
        timeout_seconds=2.0,
    )

    assert queued["status"] == "queued"
    assert final["status"] == "completed"
