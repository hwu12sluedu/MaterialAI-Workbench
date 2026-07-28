import io
import json
import zipfile
from types import SimpleNamespace

import pytest

import material_ai_workbench.rve_study_service as service
from material_ai_workbench.rve_pilot import RVEPilotConfig


def test_study_snapshot_counts_samples_and_quality_gates(tmp_path):
    snapshot = service.create_rve_study(
        RVEPilotConfig(output_dir=tmp_path, run_plate_validation=False)
    )

    assert snapshot.total_samples == 12
    assert snapshot.remaining_count == 12
    assert snapshot.completed_count == 0
    assert snapshot.status_counts == {"pending": 12}
    assert snapshot.action["status"] == "idle"
    assert service.list_rve_studies(tmp_path) == [snapshot.run_dir]


def test_background_run_next_returns_immediately_and_persists_status(
    tmp_path,
    monkeypatch,
):
    snapshot = service.create_rve_study(
        RVEPilotConfig(output_dir=tmp_path, run_plate_validation=False)
    )

    def fake_run(plan_dir, **kwargs):
        plan_path = snapshot.run_dir / "pilot_plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["samples"][0]["status"] = "completed"
        plan["samples"][0]["accepted_for_training"] = True
        plan_path.write_text(
            json.dumps(plan, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return SimpleNamespace(result={"status": "samples_processed"})

    monkeypatch.setattr(service, "run_rve_elastic_pilot_plan", fake_run)

    started = service.start_rve_study_action(
        snapshot.run_dir,
        service.ACTION_RUN_NEXT,
    )
    finished = service.wait_for_rve_study_action(snapshot.run_dir)
    refreshed = service.load_rve_study(snapshot.run_dir)

    assert started["action"] == service.ACTION_RUN_NEXT
    assert finished["status"] == "completed"
    assert finished["result_status"] == "samples_processed"
    assert refreshed.completed_count == 1
    assert refreshed.accepted_count == 1


def test_analysis_requires_four_quality_gated_training_labels(tmp_path):
    snapshot = service.create_rve_study(
        RVEPilotConfig(output_dir=tmp_path, run_plate_validation=False)
    )

    with pytest.raises(ValueError, match="4"):
        service.start_rve_study_action(
            snapshot.run_dir,
            service.ACTION_ANALYZE,
        )


def test_evidence_archive_is_auditable_and_excludes_solver_binaries(tmp_path):
    snapshot = service.create_rve_study(
        RVEPilotConfig(output_dir=tmp_path, run_plate_validation=False)
    )
    (snapshot.run_dir / "model_metrics.json").write_text(
        '{"status": "ok"}',
        encoding="utf-8",
    )
    sample_dir = snapshot.run_dir / "runs" / "sample_01"
    sample_dir.mkdir(parents=True)
    (sample_dir / "rve_training_quality.json").write_text(
        '{"accepted": true}',
        encoding="utf-8",
    )
    (sample_dir / "large.odb").write_bytes(b"solver")
    (snapshot.run_dir / "selected_models.pkl").write_bytes(b"pickle")
    (snapshot.run_dir / "model.inp").write_text("*Heading", encoding="utf-8")

    payload = service.build_rve_evidence_archive(snapshot.run_dir)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())

    assert "pilot_plan.json" in names
    assert "model_metrics.json" in names
    assert "runs/sample_01/rve_training_quality.json" in names
    assert "EVIDENCE_BOUNDARY_CN.txt" in names
    assert not any(name.endswith((".odb", ".pkl", ".inp", ".cae")) for name in names)
