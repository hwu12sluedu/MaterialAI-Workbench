from __future__ import annotations

import json
from pathlib import Path

import pytest

import material_ai_workbench.rve_external_validation as external
from material_ai_workbench.periodic_sve_abaqus import (
    apply_external_validation_evidence,
    load_periodic_sve_abaqus_run,
)
from material_ai_workbench.rve_external_validation import (
    RVEExternalValidationConfig,
    create_rve_external_validation,
    load_rve_external_validation,
    load_rve_benchmarks,
    run_rve_external_validation,
    start_rve_external_validation,
    wait_for_rve_external_validation,
)


def _passing_summary(summary: dict) -> dict:
    updated = dict(summary)
    gates = dict(updated["quality_gates"])
    gates.update(
        {
            "six_jobs_completed": True,
            "constitutive_material_card_ready": True,
            "pilot_training_label_ready": True,
        }
    )
    updated.update(
        {
            "status": "completed_label_ready",
            "abaqus_labels_available": True,
            "quality_gates": gates,
            "homogenized_properties": {
                "E1": 213_500.0,
                "E2": 142_500.0,
                "E3": 143_500.0,
                "G12": 53_500.0,
                "G13": 54_000.0,
                "G23": 45_200.0,
                "nu12": 0.192,
                "nu13": 0.196,
                "nu23": 0.254,
            },
        }
    )
    return updated


def _fake_solve(run_dir: Path | str, *, force: bool = False):
    run = load_periodic_sve_abaqus_run(run_dir)
    run.summary_path.write_text(
        json.dumps(_passing_summary(run.summary), indent=2),
        encoding="utf-8",
    )
    return load_periodic_sve_abaqus_run(run_dir)


def test_packaged_benchmark_is_source_attributed() -> None:
    benchmark = load_rve_benchmarks()[
        "ye_wang_2017_boron_aluminum_square_vf047"
    ]

    assert benchmark["arxiv_id"] == "1703.03930"
    assert benchmark["geometry"]["fiber_volume_fraction"] == pytest.approx(0.47)
    assert benchmark["constituents_mpa"]["fiber_e"] == pytest.approx(379_300.0)
    assert benchmark["reported_effective_properties"][
        "fiber_axis_youngs_modulus_mpa"
    ] == pytest.approx(213_000.0)


def test_create_external_study_prepares_six_jobs(tmp_path: Path) -> None:
    study = create_rve_external_validation(
        RVEExternalValidationConfig(
            output_dir=tmp_path,
            transverse_elements=16,
            raster_size=32,
            cpus=1,
        )
    )

    run = load_periodic_sve_abaqus_run(study.run_dir)
    assert len(list(run.job_dir.glob("micro_rve_pbc_*.inp"))) == 6
    layout = json.loads(
        (study.sve_dir / "periodic_sve_layout.json").read_text(encoding="utf-8")
    )
    assert layout["config"]["fiber_count"] == 1
    assert layout["config"]["target_vf"] == pytest.approx(0.47)


def test_passing_benchmark_writes_audited_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = create_rve_external_validation(
        RVEExternalValidationConfig(
            output_dir=tmp_path,
            transverse_elements=16,
            raster_size=32,
            cpus=1,
        )
    )
    monkeypatch.setattr(external, "solve_periodic_sve_abaqus", _fake_solve)

    finished = run_rve_external_validation(study.study_dir)

    assert finished.result["external_validation_verified"] is True
    assert finished.comparison_path.is_file()
    assert finished.plot_path.is_file()
    assert finished.report_path.is_file()
    run = load_periodic_sve_abaqus_run(finished.run_dir)
    assert run.summary["quality_gates"]["external_validation_available"] is True
    assert run.summary["external_validation_evidence_scope"] == "sample_specific"
    label = json.loads(run.dataset_row_path.read_text(encoding="utf-8"))
    assert label["fiber_e_mpa"] == pytest.approx(379_300.0)
    assert label["matrix_e_mpa"] == pytest.approx(68_300.0)


def test_failed_benchmark_cannot_open_external_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = create_rve_external_validation(
        RVEExternalValidationConfig(
            output_dir=tmp_path,
            transverse_elements=16,
            raster_size=32,
            cpus=1,
            modulus_relative_error_tolerance_percent=0.001,
        )
    )
    monkeypatch.setattr(external, "solve_periodic_sve_abaqus", _fake_solve)

    finished = run_rve_external_validation(study.study_dir)

    assert finished.result["external_validation_verified"] is False
    run = load_periodic_sve_abaqus_run(finished.run_dir)
    assert run.summary["quality_gates"]["external_validation_available"] is False


def test_external_evidence_does_not_bypass_other_production_gates(
    tmp_path: Path,
) -> None:
    study = create_rve_external_validation(
        RVEExternalValidationConfig(
            output_dir=tmp_path,
            transverse_elements=16,
            raster_size=32,
            cpus=1,
        )
    )
    run = _fake_solve(study.run_dir)
    evidence = tmp_path / "evidence.json"
    evidence.write_text('{"verified": true}', encoding="utf-8")

    promoted = apply_external_validation_evidence(
        run.run_dir,
        evidence_path=evidence,
        verified=True,
        benchmark_id="benchmark",
        scope="solver_protocol",
    )

    gates = promoted.summary["quality_gates"]
    assert gates["external_validation_available"] is True
    assert gates["mesh_convergence_verified"] is False
    assert gates["statistical_convergence_verified"] is False
    assert gates["production_training_label_ready"] is False


def test_external_validation_background_state_is_persistent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study = create_rve_external_validation(
        RVEExternalValidationConfig(
            output_dir=tmp_path,
            transverse_elements=16,
            raster_size=32,
            cpus=1,
        )
    )

    def fake_run(study_dir):
        return load_rve_external_validation(study_dir)

    monkeypatch.setattr(external, "run_rve_external_validation", fake_run)
    queued = start_rve_external_validation(study.study_dir)
    final = wait_for_rve_external_validation(
        study.study_dir,
        timeout_seconds=3.0,
    )

    assert queued["status"] == "queued"
    assert final["status"] == "completed"
