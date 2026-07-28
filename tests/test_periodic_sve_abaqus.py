from __future__ import annotations

import json
from pathlib import Path

import pytest

import material_ai_workbench.periodic_sve_abaqus as sve_abaqus
from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
)
from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    list_periodic_sve_abaqus_runs,
    load_periodic_sve_abaqus_run,
    load_periodic_sve_task_status,
    prepare_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
    start_periodic_sve_solve,
    wait_for_periodic_sve_task,
)
from material_ai_workbench.rve_homogenization import ENGINEERING_CONSTANT_KEYS


def _source_sve(tmp_path: Path) -> Path:
    result = generate_periodic_sve(
        PeriodicSVEConfig(
            name="test_periodic",
            output_dir=tmp_path / "sves",
            target_vf=0.24,
            fiber_count=6,
            raster_size=32,
            random_seed=27,
            minimum_gap=0.001,
        )
    )
    return result.run_dir


def _prepare(tmp_path: Path, *, nx: int = 2, n: int = 12):
    source = _source_sve(tmp_path)
    return prepare_periodic_sve_abaqus(
        PeriodicSVEAbaqusConfig(
            source_sve_dir=source,
            transverse_elements=n,
            extrusion_elements=nx,
            cpus=1,
        )
    )


def test_prepare_creates_six_strict_pbc_inputs(tmp_path: Path) -> None:
    run = _prepare(tmp_path, nx=3, n=12)
    summary = run.summary
    mesh = summary["phase_quality"]["mesh"]

    assert summary["status"] == "prepared"
    assert summary["abaqus_labels_available"] is False
    assert mesh["nx"] == 3
    assert mesh["ny"] == 12
    assert mesh["element_count"] == 3 * 12 * 12
    assert mesh["node_count_with_reference_nodes"] == 4 * 13 * 13 + 3
    assert len(list(run.job_dir.glob("micro_rve_pbc_*.inp"))) == 6
    assert len(list_periodic_sve_abaqus_runs(run.run_dir.parents[1])) == 1


def test_input_contains_explicit_phases_and_expected_equations(
    tmp_path: Path,
) -> None:
    run = _prepare(tmp_path, nx=2, n=10)
    text = (run.job_dir / "micro_rve_pbc_exx.inp").read_text(encoding="utf-8")
    mesh = run.summary["phase_quality"]["mesh"]

    assert "*Elset, elset=FIBER_PHASE" in text
    assert "*Elset, elset=MATRIX_PHASE" in text
    assert "*Solid Section, elset=FIBER_PHASE" in text
    assert "*Solid Section, elset=MATRIX_PHASE" in text
    assert "*Step, name=PBC_EXX" in text
    assert "S, E, IVOL" in text
    assert text.count("*Equation") == mesh["scalar_equation_count"]


def test_prepared_dataset_row_has_features_but_no_fe_labels(
    tmp_path: Path,
) -> None:
    run = _prepare(tmp_path)
    row = json.loads(run.dataset_row_path.read_text(encoding="utf-8"))

    assert row["abaqus_labels_available"] is False
    assert row["s2_zero_lag"] == pytest.approx(row["source_raster_vf"])
    assert row["feature_vector_path"].endswith("two_point_features.npz")
    assert all(row[key] is None for key in ENGINEERING_CONSTANT_KEYS)


def test_solve_promotes_only_quality_gated_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _prepare(tmp_path)
    properties = {
        "E1": 120_000.0,
        "E2": 9_000.0,
        "E3": 8_800.0,
        "nu12": 0.27,
        "nu13": 0.26,
        "nu23": 0.38,
        "G12": 5_100.0,
        "G13": 5_000.0,
        "G23": 3_200.0,
    }

    def fake_solver(*_args, **_kwargs):
        return {
            "status": "completed",
            "job_statuses": [
                {"job_name": name, "status": "completed"}
                for name in ("exx", "eyy", "ezz", "gxy", "gxz", "gyz")
            ],
            "quality_gates": {"material_card_ready": True},
            "homogenized_properties": properties,
        }

    monkeypatch.setattr(
        sve_abaqus,
        "run_micro_rve_pbc_homogenization",
        fake_solver,
    )
    solved = solve_periodic_sve_abaqus(run.run_dir)
    row = json.loads(solved.dataset_row_path.read_text(encoding="utf-8"))

    assert solved.summary["status"] == "completed_label_ready"
    assert solved.summary["abaqus_labels_available"] is True
    assert row["pilot_training_label_ready"] is True
    assert row["production_training_label_ready"] is False
    assert row["E2"] == pytest.approx(9_000.0)
    assert load_periodic_sve_abaqus_run(run.run_dir).summary == solved.summary


def test_invalid_source_geometry_is_rejected(tmp_path: Path) -> None:
    source = _source_sve(tmp_path)
    layout_path = source / "periodic_sve_layout.json"
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    layout["quality"]["no_overlap"] = False
    layout_path.write_text(json.dumps(layout, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="explicit two-phase quality gate"):
        prepare_periodic_sve_abaqus(
            PeriodicSVEAbaqusConfig(
                source_sve_dir=source,
                transverse_elements=12,
            )
        )


def test_background_solve_returns_immediately_and_persists_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _prepare(tmp_path)

    def fake_solve(run_dir, *, force=False):
        assert Path(run_dir) == run.run_dir
        assert force is False
        return load_periodic_sve_abaqus_run(run_dir)

    monkeypatch.setattr(
        sve_abaqus,
        "solve_periodic_sve_abaqus",
        fake_solve,
    )
    queued = start_periodic_sve_solve(run.run_dir)
    final = wait_for_periodic_sve_task(run.run_dir, timeout_seconds=2.0)

    assert queued["status"] == "queued"
    assert final["status"] == "completed"
    assert final["result_status"] == "prepared"
    assert load_periodic_sve_task_status(run.run_dir) == final


def test_read_json_retries_transient_windows_lock() -> None:
    class TransientLockedPath:
        def __init__(self) -> None:
            self.attempts = 0

        def read_text(self, *, encoding: str) -> str:
            assert encoding == "utf-8"
            self.attempts += 1
            if self.attempts < 3:
                raise PermissionError("temporary Windows file lock")
            return '{"status": "completed"}'

    path = TransientLockedPath()
    payload = sve_abaqus._read_json(path)

    assert payload == {"status": "completed"}
    assert path.attempts == 3
