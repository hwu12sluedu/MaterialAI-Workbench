"""Abaqus label production for random geometrically periodic fiber SVEs."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from material_ai_workbench.composite_workflow import (
    CompositePlateConfig,
    micro_rve_load_cases,
    run_micro_rve_pbc_homogenization,
    write_micro_pbc_postprocess_script,
)
from material_ai_workbench.config import (
    ABAQUS_BAT,
    ABAQUS_SMAPYTHON,
)
from material_ai_workbench.periodic_sve import rasterize_periodic_fibers
from material_ai_workbench.rve_homogenization import ENGINEERING_CONSTANT_KEYS

MANIFEST_FILE = "periodic_sve_abaqus_manifest.json"
SUMMARY_FILE = "periodic_sve_abaqus_summary.json"
REPORT_FILE = "periodic_sve_abaqus_report_cn.md"
DATASET_ROW_FILE = "periodic_sve_label_row.json"
DATASET_CSV_FILE = "periodic_sve_label_row.csv"
TASK_FILE = "periodic_sve_task.json"
ACTIVE_TASK_STATES = {"queued", "running"}
TERMINAL_TASK_STATES = {"completed", "failed", "interrupted"}

_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_RUN_DIR: Path | None = None


@dataclass
class PeriodicSVEAbaqusConfig:
    """Configuration for one elastic six-loadcase SVE homogenization run."""

    source_sve_dir: Path
    name: str = "elastic_pbc"
    output_dir: Path | None = None
    transverse_elements: int = 24
    extrusion_elements: int = 2
    extrusion_length: float = 1.0
    macro_strain: float = 0.001
    fiber_e: float = 230_000.0
    fiber_nu: float = 0.20
    matrix_e: float = 3_500.0
    matrix_nu: float = 0.35
    cpus: int = 2
    abaqus_bat: Path = ABAQUS_BAT
    smapython: Path = ABAQUS_SMAPYTHON


@dataclass(frozen=True)
class PeriodicSVEAbaqusRun:
    """Paths and current state for one prepared or solved SVE run."""

    run_dir: Path
    manifest_path: Path
    summary_path: Path
    report_path: Path
    job_dir: Path
    plan_path: Path
    postprocess_script_path: Path
    run_script_path: Path
    dataset_row_path: Path
    dataset_csv_path: Path
    summary: dict[str, Any]


def prepare_periodic_sve_abaqus(
    config: PeriodicSVEAbaqusConfig,
) -> PeriodicSVEAbaqusRun:
    """Create auditable Abaqus PBC inputs without submitting a solver job."""

    _validate_config(config)
    source_dir = Path(config.source_sve_dir).expanduser().resolve()
    layout_path = source_dir / "periodic_sve_layout.json"
    feature_path = source_dir / "two_point_features.npz"
    if not layout_path.is_file():
        raise FileNotFoundError(f"Periodic SVE layout not found: {layout_path}")
    if not feature_path.is_file():
        raise FileNotFoundError(f"Periodic SVE feature file not found: {feature_path}")

    layout = _read_json(layout_path)
    centers = np.asarray(layout.get("centers", []), dtype=float)
    radius = float(layout.get("fiber_radius", 0.0))
    source_config = layout.get("config", {})
    cell_size = float(source_config.get("cell_size", 1.0))
    if centers.ndim != 2 or centers.shape[1:] != (2,) or len(centers) == 0:
        raise ValueError("Periodic SVE layout must contain centers with shape (n, 2)")
    if radius <= 0.0 or cell_size <= 0.0:
        raise ValueError("Periodic SVE layout has invalid radius or cell size")

    solver_phase = rasterize_periodic_fibers(
        centers,
        radius=radius,
        cell_size=cell_size,
        raster_size=int(config.transverse_elements),
    )
    phase_metrics = _phase_quality(
        solver_phase,
        layout=layout,
        radius=radius,
        cell_size=cell_size,
        extrusion_elements=int(config.extrusion_elements),
    )
    if not phase_metrics["quality_gates"]["explicit_two_phase_mesh_ready"]:
        raise ValueError(
            "Periodic SVE cannot be meshed because source geometry or phase "
            "assignment failed the explicit two-phase quality gate."
        )

    output_root = (
        Path(config.output_dir).expanduser().resolve()
        if config.output_dir is not None
        else source_dir / "abaqus_runs"
    )
    run_dir = _unique_dir(output_root, config.name)
    job_dir = run_dir / "jobs"
    job_dir.mkdir(parents=True, exist_ok=False)

    effective_config = _composite_config(
        config,
        raster_vf=float(np.mean(solver_phase)),
        cell_size=cell_size,
    )
    jobs: dict[str, Path] = {}
    for case_name, case in micro_rve_load_cases(effective_config).items():
        path = job_dir / f"micro_rve_pbc_{case_name.lower()}.inp"
        _write_phase_map_pbc_input(
            path,
            config=effective_config,
            phase_map=solver_phase,
            case_name=case_name,
            case=case,
        )
        jobs[case_name] = path

    plan_path = run_dir / "pbc_loadcase_plan.json"
    postprocess_script_path = run_dir / "extract_rve_effective_stiffness.py"
    run_script_path = run_dir / "run_pbc_jobs.ps1"
    dataset_row_path = run_dir / DATASET_ROW_FILE
    dataset_csv_path = run_dir / DATASET_CSV_FILE
    np.savez_compressed(
        run_dir / "solver_phase_map.npz",
        phase_map=solver_phase.astype(np.uint8),
        centers=centers,
        fiber_radius=np.asarray([radius], dtype=float),
    )
    _write_solver_phase_csv(run_dir / "solver_phase_map.csv", solver_phase)
    _write_plan(
        plan_path,
        config=effective_config,
        source_dir=source_dir,
        jobs=jobs,
        phase_metrics=phase_metrics,
    )
    _write_run_script(
        run_script_path,
        config=effective_config,
        job_dir=job_dir,
        jobs=jobs,
        postprocess_script_path=postprocess_script_path,
    )
    write_micro_pbc_postprocess_script(
        postprocess_script_path,
        effective_config,
        job_dir,
    )

    input_hashes = {case_name: _sha256(path) for case_name, path in jobs.items()}
    manifest = {
        "schema_version": 1,
        "created_at": _now(),
        "source_sve_dir": str(source_dir),
        "source_layout": str(layout_path),
        "source_features": str(feature_path),
        "source_hashes": {
            "layout_sha256": _sha256(layout_path),
            "features_sha256": _sha256(feature_path),
        },
        "config": _json_ready(asdict(config)),
        "effective_composite_config": _json_ready(asdict(effective_config)),
        "mesh": phase_metrics["mesh"],
        "phase_quality": phase_metrics,
        "paths": {
            "run_dir": str(run_dir),
            "job_dir": str(job_dir),
            "plan": str(plan_path),
            "postprocess_script": str(postprocess_script_path),
            "run_script": str(run_script_path),
            "solver_phase_map": str(run_dir / "solver_phase_map.npz"),
            "dataset_row": str(dataset_row_path),
            "dataset_csv": str(dataset_csv_path),
        },
        "jobs": {
            case_name: {
                "input": str(path),
                "sha256": input_hashes[case_name],
            }
            for case_name, path in jobs.items()
        },
    }
    manifest_path = run_dir / MANIFEST_FILE
    _write_json(manifest_path, manifest)

    summary = {
        "schema_version": 1,
        "status": "prepared",
        "created_at": manifest["created_at"],
        "updated_at": _now(),
        "source_sve_dir": str(source_dir),
        "run_dir": str(run_dir),
        "abaqus_labels_available": False,
        "claim_boundary": (
            "Six strict-PBC Abaqus inputs have been generated from an explicit "
            "fiber/matrix voxel mesh. No FE labels are claimed until all jobs "
            "finish and constitutive quality gates pass."
        ),
        "phase_quality": phase_metrics,
        "solver": {},
        "quality_gates": {
            **phase_metrics["quality_gates"],
            "six_jobs_completed": False,
            "constitutive_material_card_ready": False,
            "pilot_training_label_ready": False,
            "mesh_convergence_verified": False,
            "statistical_convergence_verified": False,
            "external_validation_available": False,
            "production_training_label_ready": False,
        },
        "homogenized_properties": {},
        "dataset_row": str(dataset_row_path),
    }
    _write_json(run_dir / SUMMARY_FILE, summary)
    _write_dataset_row(
        run_dir,
        manifest=manifest,
        summary=summary,
        layout=layout,
        feature_path=feature_path,
    )
    _write_report(run_dir, manifest=manifest, summary=summary)
    return load_periodic_sve_abaqus_run(run_dir)


def solve_periodic_sve_abaqus(
    run_dir: Path | str,
    *,
    force: bool = False,
) -> PeriodicSVEAbaqusRun:
    """Run all six Abaqus jobs, extract ODB fields and reconstruct stiffness."""

    root = _validated_run_dir(run_dir)
    manifest = _read_json(root / MANIFEST_FILE)
    previous = _read_json(root / SUMMARY_FILE)
    if previous.get("abaqus_labels_available") and not force:
        return load_periodic_sve_abaqus_run(root)

    config = _effective_config_from_manifest(manifest)
    job_dir = Path(manifest["paths"]["job_dir"])
    postprocess_script = Path(manifest["paths"]["postprocess_script"])
    solver_summary = run_micro_rve_pbc_homogenization(
        config,
        job_dir,
        postprocess_script,
        root,
    )
    phase_quality = manifest.get("phase_quality", {})
    phase_gates = phase_quality.get("quality_gates", {})
    jobs_completed = bool(solver_summary.get("job_statuses")) and all(
        row.get("status") == "completed"
        for row in solver_summary.get("job_statuses", [])
    )
    constitutive_ready = bool(
        solver_summary.get("quality_gates", {}).get("material_card_ready")
    )
    pilot_ready = bool(
        phase_gates.get("explicit_two_phase_mesh_ready")
        and jobs_completed
        and constitutive_ready
    )
    if pilot_ready:
        status = "completed_label_ready"
    elif solver_summary.get("status") in {
        "completed_quality_gate_failed",
        "invalid_homogenization_data",
    }:
        status = "completed_quality_gate_failed"
    else:
        status = "solver_incomplete"

    summary = {
        **previous,
        "status": status,
        "updated_at": _now(),
        "abaqus_labels_available": pilot_ready,
        "claim_boundary": (
            "Abaqus-derived elastic constants are pilot labels from one mesh "
            "resolution. Production evidence still requires mesh convergence "
            "and independent experimental or literature validation."
            if pilot_ready
            else previous.get("claim_boundary", "")
        ),
        "solver": solver_summary,
        "quality_gates": {
            **phase_gates,
            "six_jobs_completed": jobs_completed,
            "constitutive_material_card_ready": constitutive_ready,
            "pilot_training_label_ready": pilot_ready,
            "mesh_convergence_verified": False,
            "statistical_convergence_verified": False,
            "external_validation_available": False,
            "production_training_label_ready": False,
        },
        "homogenized_properties": solver_summary.get("homogenized_properties", {}),
    }
    _write_json(root / SUMMARY_FILE, summary)
    layout = _read_json(Path(manifest["source_layout"]))
    _write_dataset_row(
        root,
        manifest=manifest,
        summary=summary,
        layout=layout,
        feature_path=Path(manifest["source_features"]),
    )
    _write_report(root, manifest=manifest, summary=summary)
    return load_periodic_sve_abaqus_run(root)


def run_periodic_sve_abaqus(
    config: PeriodicSVEAbaqusConfig,
    *,
    solve: bool = True,
) -> PeriodicSVEAbaqusRun:
    """Prepare one SVE and optionally execute the complete Abaqus workflow."""

    prepared = prepare_periodic_sve_abaqus(config)
    if not solve:
        return prepared
    return solve_periodic_sve_abaqus(prepared.run_dir)


def load_periodic_sve_abaqus_run(
    run_dir: Path | str,
) -> PeriodicSVEAbaqusRun:
    """Load one prepared or solved SVE run."""

    root = _validated_run_dir(run_dir)
    manifest = _read_json(root / MANIFEST_FILE)
    paths = manifest.get("paths", {})
    summary_path = root / SUMMARY_FILE
    return PeriodicSVEAbaqusRun(
        run_dir=root,
        manifest_path=root / MANIFEST_FILE,
        summary_path=summary_path,
        report_path=root / REPORT_FILE,
        job_dir=Path(paths.get("job_dir", root / "jobs")),
        plan_path=Path(paths.get("plan", root / "pbc_loadcase_plan.json")),
        postprocess_script_path=Path(
            paths.get(
                "postprocess_script",
                root / "extract_rve_effective_stiffness.py",
            )
        ),
        run_script_path=Path(paths.get("run_script", root / "run_pbc_jobs.ps1")),
        dataset_row_path=Path(paths.get("dataset_row", root / DATASET_ROW_FILE)),
        dataset_csv_path=Path(paths.get("dataset_csv", root / DATASET_CSV_FILE)),
        summary=_read_json(summary_path),
    )


def list_periodic_sve_abaqus_runs(
    source_sve_dir: Path | str,
) -> list[Path]:
    """List prepared Abaqus runs for one source SVE, newest first."""

    root = Path(source_sve_dir).expanduser().resolve() / "abaqus_runs"
    if not root.is_dir():
        return []
    runs = [
        path
        for path in root.iterdir()
        if path.is_dir() and (path / MANIFEST_FILE).is_file()
    ]
    return sorted(
        runs,
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )


def apply_mesh_convergence_evidence(
    run_dir: Path | str,
    *,
    evidence_path: Path | str,
    verified: bool,
    study_id: str = "",
    scope: str = "sample_specific",
) -> PeriodicSVEAbaqusRun:
    """Attach audited mesh-convergence evidence to one solved label run."""

    root = _validated_run_dir(run_dir)
    manifest = _read_json(root / MANIFEST_FILE)
    summary = _read_json(root / SUMMARY_FILE)
    if not summary.get("abaqus_labels_available"):
        raise ValueError(
            "Mesh-convergence evidence can only be attached to a solved "
            "quality-gated Abaqus label run."
        )
    evidence = Path(evidence_path).expanduser().resolve()
    if not evidence.is_file():
        raise FileNotFoundError(f"Mesh-convergence evidence not found: {evidence}")
    gates = dict(summary.get("quality_gates", {}))
    gates["mesh_convergence_verified"] = bool(verified)
    gates["production_training_label_ready"] = bool(
        gates.get("pilot_training_label_ready")
        and gates.get("mesh_convergence_verified")
        and gates.get("statistical_convergence_verified")
        and gates.get("external_validation_available")
    )
    summary.update(
        {
            "updated_at": _now(),
            "quality_gates": gates,
            "mesh_convergence_evidence": str(evidence),
            "mesh_convergence_study_id": study_id,
            "mesh_convergence_evidence_scope": scope,
        }
    )
    _write_json(root / SUMMARY_FILE, summary)
    layout = _read_json(Path(manifest["source_layout"]))
    _write_dataset_row(
        root,
        manifest=manifest,
        summary=summary,
        layout=layout,
        feature_path=Path(manifest["source_features"]),
    )
    _write_report(root, manifest=manifest, summary=summary)
    return load_periodic_sve_abaqus_run(root)


def apply_statistical_convergence_evidence(
    run_dir: Path | str,
    *,
    evidence_path: Path | str,
    verified: bool,
    study_id: str = "",
) -> PeriodicSVEAbaqusRun:
    """Attach audited multi-realization evidence to one solved label run."""

    root = _validated_run_dir(run_dir)
    manifest = _read_json(root / MANIFEST_FILE)
    summary = _read_json(root / SUMMARY_FILE)
    if not summary.get("abaqus_labels_available"):
        raise ValueError(
            "Statistical-convergence evidence can only be attached to a "
            "solved quality-gated Abaqus label run."
        )
    evidence = Path(evidence_path).expanduser().resolve()
    if not evidence.is_file():
        raise FileNotFoundError(
            f"Statistical-convergence evidence not found: {evidence}"
        )
    gates = dict(summary.get("quality_gates", {}))
    gates["statistical_convergence_verified"] = bool(verified)
    gates["production_training_label_ready"] = bool(
        gates.get("pilot_training_label_ready")
        and gates.get("mesh_convergence_verified")
        and gates.get("statistical_convergence_verified")
        and gates.get("external_validation_available")
    )
    summary.update(
        {
            "updated_at": _now(),
            "quality_gates": gates,
            "statistical_convergence_evidence": str(evidence),
            "statistical_convergence_study_id": study_id,
        }
    )
    _write_json(root / SUMMARY_FILE, summary)
    layout = _read_json(Path(manifest["source_layout"]))
    _write_dataset_row(
        root,
        manifest=manifest,
        summary=summary,
        layout=layout,
        feature_path=Path(manifest["source_features"]),
    )
    _write_report(root, manifest=manifest, summary=summary)
    return load_periodic_sve_abaqus_run(root)


def apply_external_validation_evidence(
    run_dir: Path | str,
    *,
    evidence_path: Path | str,
    verified: bool,
    benchmark_id: str,
    scope: str = "solver_protocol",
) -> PeriodicSVEAbaqusRun:
    """Attach an audited external benchmark to one solved label run."""

    root = _validated_run_dir(run_dir)
    manifest = _read_json(root / MANIFEST_FILE)
    summary = _read_json(root / SUMMARY_FILE)
    if not summary.get("abaqus_labels_available"):
        raise ValueError(
            "External-validation evidence can only be attached to a solved "
            "quality-gated Abaqus label run."
        )
    evidence = Path(evidence_path).expanduser().resolve()
    if not evidence.is_file():
        raise FileNotFoundError(
            f"External-validation evidence not found: {evidence}"
        )
    if not str(benchmark_id).strip():
        raise ValueError("benchmark_id must not be empty.")
    if scope not in {"sample_specific", "solver_protocol"}:
        raise ValueError(
            "scope must be either 'sample_specific' or 'solver_protocol'."
        )
    gates = dict(summary.get("quality_gates", {}))
    gates["external_validation_available"] = bool(verified)
    gates["production_training_label_ready"] = bool(
        gates.get("pilot_training_label_ready")
        and gates.get("mesh_convergence_verified")
        and gates.get("statistical_convergence_verified")
        and gates.get("external_validation_available")
    )
    summary.update(
        {
            "updated_at": _now(),
            "quality_gates": gates,
            "external_validation_evidence": str(evidence),
            "external_validation_benchmark_id": str(benchmark_id),
            "external_validation_evidence_scope": scope,
        }
    )
    _write_json(root / SUMMARY_FILE, summary)
    layout = _read_json(Path(manifest["source_layout"]))
    _write_dataset_row(
        root,
        manifest=manifest,
        summary=summary,
        layout=layout,
        feature_path=Path(manifest["source_features"]),
    )
    _write_report(root, manifest=manifest, summary=summary)
    return load_periodic_sve_abaqus_run(root)


def load_periodic_sve_task_status(
    run_dir: Path | str,
) -> dict[str, Any]:
    """Return persistent background-solve state and detect interruption."""

    root = _validated_run_dir(run_dir)
    task_path = root / TASK_FILE
    if not task_path.is_file():
        return {"status": "idle"}
    status = _read_json(task_path)
    if status.get("status") not in ACTIVE_TASK_STATES:
        return status
    with _BACKGROUND_LOCK:
        thread_matches = bool(
            _ACTIVE_THREAD is not None
            and _ACTIVE_THREAD.is_alive()
            and _ACTIVE_RUN_DIR == root
        )
    if thread_matches:
        return status
    interrupted = {
        **status,
        "status": "interrupted",
        "finished_at": _now(),
        "error": (
            "The desktop background process ended before the solve completed. "
            "Existing Abaqus files are preserved and the run can be inspected."
        ),
    }
    _write_json(task_path, interrupted)
    return interrupted


def start_periodic_sve_solve(
    run_dir: Path | str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Start one guarded Abaqus solve thread and return immediately."""

    global _ACTIVE_RUN_DIR, _ACTIVE_THREAD

    root = _validated_run_dir(run_dir)
    current = load_periodic_sve_abaqus_run(root)
    if current.summary.get("abaqus_labels_available") and not force:
        raise ValueError("This SVE already has quality-gated Abaqus labels.")
    task = load_periodic_sve_task_status(root)
    if task.get("status") in ACTIVE_TASK_STATES:
        raise RuntimeError("This SVE solve is already running.")
    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            active_name = _ACTIVE_RUN_DIR.name if _ACTIVE_RUN_DIR else "unknown"
            raise RuntimeError(f"Another periodic SVE solve is running: {active_name}")
        status = {
            "schema_version": 1,
            "task_id": uuid.uuid4().hex,
            "action": "solve_six_pbc_jobs",
            "status": "queued",
            "run_dir": str(root),
            "created_at": _now(),
            "started_at": "",
            "finished_at": "",
            "error": "",
        }
        _write_json(root / TASK_FILE, status)
        thread = threading.Thread(
            target=_run_background_solve,
            args=(root, bool(force), status),
            name="periodic-sve-abaqus-solve",
            daemon=True,
        )
        _ACTIVE_RUN_DIR = root
        _ACTIVE_THREAD = thread
        thread.start()
    return status


def wait_for_periodic_sve_task(
    run_dir: Path | str,
    *,
    timeout_seconds: float = 10.0,
    poll_seconds: float = 0.02,
) -> dict[str, Any]:
    """Wait for a background task in tests or command-line integrations."""

    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while time.monotonic() <= deadline:
        status = load_periodic_sve_task_status(run_dir)
        if status.get("status") in TERMINAL_TASK_STATES:
            return status
        time.sleep(max(0.001, poll_seconds))
    raise TimeoutError(f"Periodic SVE solve did not finish within {timeout_seconds}s")


def _run_background_solve(
    root: Path,
    force: bool,
    initial_status: dict[str, Any],
) -> None:
    global _ACTIVE_RUN_DIR, _ACTIVE_THREAD

    running = {
        **initial_status,
        "status": "running",
        "started_at": _now(),
    }
    _write_json(root / TASK_FILE, running)
    try:
        result = solve_periodic_sve_abaqus(root, force=force)
        final = {
            **running,
            "status": "completed",
            "finished_at": _now(),
            "result_status": result.summary.get("status"),
            "abaqus_labels_available": bool(
                result.summary.get("abaqus_labels_available")
            ),
        }
    except Exception as exc:
        final = {
            **running,
            "status": "failed",
            "finished_at": _now(),
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=20),
        }
    try:
        _write_json(root / TASK_FILE, final)
    finally:
        with _BACKGROUND_LOCK:
            if _ACTIVE_RUN_DIR == root:
                _ACTIVE_RUN_DIR = None
                _ACTIVE_THREAD = None


def _write_phase_map_pbc_input(
    path: Path,
    *,
    config: CompositePlateConfig,
    phase_map: np.ndarray,
    case_name: str,
    case: dict[str, Any],
) -> None:
    phase = np.asarray(phase_map, dtype=np.uint8)
    ny, nz = phase.shape
    nx = int(config.micro_nx)
    lx = float(config.micro_length)
    ly = float(config.micro_width)
    lz = float(config.micro_height)
    dx = lx / nx
    dy = ly / ny
    dz = lz / nz

    def node_id(i: int, j: int, k: int) -> int:
        return 1 + i * (ny + 1) * (nz + 1) + j * (nz + 1) + k

    last_grid_node = node_id(nx, ny, nz)
    ref_nodes = {
        "REF_X": last_grid_node + 1,
        "REF_Y": last_grid_node + 2,
        "REF_Z": last_grid_node + 3,
    }
    lines = [
        "*Heading",
        f"** Random periodic SVE load case {case_name}",
        "** Explicit fiber/matrix voxel mesh generated by MaterialAI Workbench",
        "** Strict periodic displacement equations with three jump nodes",
        "*Preprint, echo=NO, model=NO, history=NO, contact=NO",
        "*Node",
    ]
    for i in range(nx + 1):
        for j in range(ny + 1):
            for k in range(nz + 1):
                lines.append(
                    f"{node_id(i, j, k)}, "
                    f"{i * dx:.10g}, {j * dy:.10g}, {k * dz:.10g}"
                )
    lines.extend(
        [
            f"{ref_nodes['REF_X']}, {lx + dx:.10g}, 0.0, 0.0",
            f"{ref_nodes['REF_Y']}, {lx + dx:.10g}, {dy:.10g}, 0.0",
            f"{ref_nodes['REF_Z']}, {lx + dx:.10g}, {2.0 * dy:.10g}, 0.0",
            "*Element, type=C3D8R",
        ]
    )

    fiber_elements: list[int] = []
    matrix_elements: list[int] = []
    element_id = 0
    for i in range(nx):
        for j in range(ny):
            for k in range(nz):
                element_id += 1
                connectivity = (
                    node_id(i, j, k),
                    node_id(i + 1, j, k),
                    node_id(i + 1, j + 1, k),
                    node_id(i, j + 1, k),
                    node_id(i, j, k + 1),
                    node_id(i + 1, j, k + 1),
                    node_id(i + 1, j + 1, k + 1),
                    node_id(i, j + 1, k + 1),
                )
                lines.append(
                    f"{element_id}, " + ", ".join(str(item) for item in connectivity)
                )
                if phase[j, k] == 1:
                    fiber_elements.append(element_id)
                else:
                    matrix_elements.append(element_id)

    _append_id_set(lines, "FIBER_PHASE", fiber_elements, kind="Elset")
    _append_id_set(lines, "MATRIX_PHASE", matrix_elements, kind="Elset")
    _append_id_set(
        lines,
        "ANCHOR_NODE",
        [node_id(0, 0, 0)],
        kind="Nset",
    )
    for ref_name, ref_node in ref_nodes.items():
        _append_id_set(lines, ref_name, [ref_node], kind="Nset")
    _append_face_sets(lines, nx, ny, nz, node_id)
    lines.extend(
        [
            "*Material, name=FIBER_MATERIAL",
            "*Elastic",
            f"{config.fiber_e:.10g}, {config.fiber_nu:.10g}",
            "*Material, name=MATRIX_MATERIAL",
            "*Elastic",
            f"{config.matrix_e:.10g}, {config.matrix_nu:.10g}",
            "*Solid Section, elset=FIBER_PHASE, material=FIBER_MATERIAL",
            ",",
            "*Solid Section, elset=MATRIX_PHASE, material=MATRIX_MATERIAL",
            ",",
        ]
    )
    _append_periodic_equations(lines, nx, ny, nz, node_id, ref_nodes)
    lines.extend(
        [
            f"*Step, name=PBC_{case_name}, nlgeom=NO",
            "*Static",
            "0.1, 1.0, 1e-08, 0.1",
            *_boundary_lines(case_name, case),
            "*Output, field",
            "*Node Output",
            "U, RF",
            "*Element Output, directions=YES",
            "S, E, IVOL",
            "*End Step",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _append_periodic_equations(
    lines: list[str],
    nx: int,
    ny: int,
    nz: int,
    node_id: Any,
    ref_nodes: dict[str, int],
) -> None:
    lines.append("** Unique face/edge/corner partition for periodic equations")
    for j in range(ny + 1):
        for k in range(nz + 1):
            _append_ref_equation(
                lines,
                node_id(nx, j, k),
                node_id(0, j, k),
                ref_nodes["REF_X"],
            )
    for i in range(nx):
        for k in range(nz + 1):
            _append_ref_equation(
                lines,
                node_id(i, ny, k),
                node_id(i, 0, k),
                ref_nodes["REF_Y"],
            )
    for i in range(nx):
        for j in range(ny):
            _append_ref_equation(
                lines,
                node_id(i, j, nz),
                node_id(i, j, 0),
                ref_nodes["REF_Z"],
            )


def _append_ref_equation(
    lines: list[str],
    plus_node: int,
    minus_node: int,
    ref_node: int,
) -> None:
    for dof in (1, 2, 3):
        lines.extend(
            [
                "*Equation",
                "3",
                (
                    f"{plus_node}, {dof}, 1.0, "
                    f"{minus_node}, {dof}, -1.0, "
                    f"{ref_node}, {dof}, -1.0"
                ),
            ]
        )


def _append_face_sets(
    lines: list[str],
    nx: int,
    ny: int,
    nz: int,
    node_id: Any,
) -> None:
    _append_id_set(
        lines,
        "XMIN_FACE",
        [node_id(0, j, k) for j in range(ny + 1) for k in range(nz + 1)],
        kind="Nset",
    )
    _append_id_set(
        lines,
        "XMAX_FACE",
        [node_id(nx, j, k) for j in range(ny + 1) for k in range(nz + 1)],
        kind="Nset",
    )
    _append_id_set(
        lines,
        "YMIN_FACE",
        [node_id(i, 0, k) for i in range(nx + 1) for k in range(nz + 1)],
        kind="Nset",
    )
    _append_id_set(
        lines,
        "YMAX_FACE",
        [node_id(i, ny, k) for i in range(nx + 1) for k in range(nz + 1)],
        kind="Nset",
    )
    _append_id_set(
        lines,
        "ZMIN_FACE",
        [node_id(i, j, 0) for i in range(nx + 1) for j in range(ny + 1)],
        kind="Nset",
    )
    _append_id_set(
        lines,
        "ZMAX_FACE",
        [node_id(i, j, nz) for i in range(nx + 1) for j in range(ny + 1)],
        kind="Nset",
    )


def _append_id_set(
    lines: list[str],
    name: str,
    ids: list[int],
    *,
    kind: str,
) -> None:
    lines.append(f"*{kind}, {kind.lower()}={name}")
    for start in range(0, len(ids), 16):
        lines.append(", ".join(str(item) for item in ids[start : start + 16]))


def _boundary_lines(
    case_name: str,
    case: dict[str, Any],
) -> list[str]:
    jumps = case.get("reference_jumps")
    if not isinstance(jumps, dict):
        raise ValueError(f"Load case {case_name} has no reference jumps")
    lines = ["*Boundary", "ANCHOR_NODE, 1, 3, 0.0"]
    for ref_name in ("REF_X", "REF_Y", "REF_Z"):
        values = jumps.get(ref_name)
        if not isinstance(values, list) or len(values) != 3:
            raise ValueError(f"Load case {case_name} has invalid jumps for {ref_name}")
        for dof, value in enumerate(values, start=1):
            lines.append(f"{ref_name}, {dof}, {dof}, {float(value):.10g}")
    return lines


def _phase_quality(
    phase_map: np.ndarray,
    *,
    layout: dict[str, Any],
    radius: float,
    cell_size: float,
    extrusion_elements: int,
) -> dict[str, Any]:
    phase = np.asarray(phase_map, dtype=np.uint8)
    ny, nz = phase.shape
    fiber_count = int(np.count_nonzero(phase))
    matrix_count = int(phase.size - fiber_count)
    source_quality = layout.get("quality", {})
    target_vf = float(layout.get("config", {}).get("target_vf", 0.0))
    raster_vf = float(np.mean(phase))
    fiber_diameter_cells = 2.0 * radius / cell_size * min(ny, nz)
    periodic_source = bool(
        layout.get("generator") == "periodic_random_sequential_adsorption"
        and source_quality.get("periodic_minimum_image_checked")
    )
    binary = bool(np.all(np.logical_or(phase == 0, phase == 1)))
    both_phases = bool(fiber_count > 0 and matrix_count > 0)
    geometry_valid = bool(
        source_quality.get("centers_in_primary_cell")
        and source_quality.get("no_overlap")
    )
    nx = int(extrusion_elements)
    equation_pairs = (ny + 1) * (nz + 1) + nx * (nz + 1) + nx * ny
    return {
        "source_geometry_quality": source_quality,
        "mesh": {
            "element_type": "C3D8R",
            "nx": nx,
            "ny": ny,
            "nz": nz,
            "element_count": nx * ny * nz,
            "node_count_with_reference_nodes": (nx + 1) * (ny + 1) * (nz + 1) + 3,
            "fiber_element_count": nx * fiber_count,
            "matrix_element_count": nx * matrix_count,
            "periodic_node_pair_count": equation_pairs,
            "scalar_equation_count": 3 * equation_pairs,
            "fiber_diameter_cells_transverse": fiber_diameter_cells,
        },
        "target_vf": target_vf,
        "solver_raster_vf": raster_vf,
        "solver_raster_vf_absolute_error": abs(raster_vf - target_vf),
        "phase_map_is_binary": binary,
        "both_phases_present": both_phases,
        "periodic_source_generator_verified": periodic_source,
        "quality_gates": {
            "source_geometry_valid": geometry_valid,
            "periodic_source_generator_verified": periodic_source,
            "binary_phase_assignment": binary,
            "fiber_and_matrix_present": both_phases,
            "target_vf_within_0_03": abs(raster_vf - target_vf) <= 0.03,
            "fiber_diameter_at_least_4_cells": fiber_diameter_cells >= 4.0,
            "unique_periodic_equation_partition": True,
            "explicit_two_phase_mesh_ready": bool(
                geometry_valid and periodic_source and binary and both_phases
            ),
        },
    }


def _composite_config(
    config: PeriodicSVEAbaqusConfig,
    *,
    raster_vf: float,
    cell_size: float,
) -> CompositePlateConfig:
    return CompositePlateConfig(
        name=config.name,
        fiber_volume_fraction=raster_vf,
        fiber_e=config.fiber_e,
        fiber_nu=config.fiber_nu,
        matrix_e=config.matrix_e,
        matrix_nu=config.matrix_nu,
        interface_efficiency=1.0,
        interface_thickness_ratio=0.0,
        micro_length=config.extrusion_length,
        micro_width=cell_size,
        micro_height=cell_size,
        micro_nx=config.extrusion_elements,
        micro_ny=config.transverse_elements,
        micro_nz=config.transverse_elements,
        micro_load_strain=config.macro_strain,
        abaqus_bat=Path(config.abaqus_bat),
        smapython=Path(config.smapython),
        cpus=config.cpus,
    )


def _effective_config_from_manifest(
    manifest: dict[str, Any],
) -> CompositePlateConfig:
    payload = dict(manifest.get("effective_composite_config", {}))
    payload["output_dir"] = Path(payload.get("output_dir", "."))
    payload["abaqus_bat"] = Path(payload.get("abaqus_bat", ABAQUS_BAT))
    payload["smapython"] = Path(payload.get("smapython", ABAQUS_SMAPYTHON))
    return CompositePlateConfig(**payload)


def _write_plan(
    path: Path,
    *,
    config: CompositePlateConfig,
    source_dir: Path,
    jobs: dict[str, Path],
    phase_metrics: dict[str, Any],
) -> None:
    cases = micro_rve_load_cases(config)
    payload = {
        "schema_version": 1,
        "purpose": "random periodic SVE elastic homogenization",
        "source_sve_dir": str(source_dir),
        "boundary_condition_type": "strict_periodic_displacement_equations",
        "phase_model": "explicit_fiber_matrix_voxels",
        "macro_strain": config.micro_load_strain,
        "phase_quality": phase_metrics,
        "load_cases": {
            name: {**case, "job_input": str(jobs[name])} for name, case in cases.items()
        },
    }
    _write_json(path, payload)


def _write_run_script(
    path: Path,
    *,
    config: CompositePlateConfig,
    job_dir: Path,
    jobs: dict[str, Path],
    postprocess_script_path: Path,
) -> None:
    lines = [
        "$ErrorActionPreference = 'Stop'",
        f"Set-Location -LiteralPath '{job_dir.resolve()}'",
    ]
    for input_path in jobs.values():
        lines.append(
            f"& '{Path(config.abaqus_bat)}' "
            f"job={input_path.stem} input='{input_path.resolve()}' "
            f"cpus={int(config.cpus)} interactive"
        )
    lines.append(f"& '{Path(config.smapython)}' '{postprocess_script_path.resolve()}'")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_solver_phase_csv(path: Path, phase_map: np.ndarray) -> None:
    phase = np.asarray(phase_map, dtype=np.uint8)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("iy", "iz", "phase_code", "phase"),
        )
        writer.writeheader()
        for iy in range(phase.shape[0]):
            for iz in range(phase.shape[1]):
                is_fiber = bool(phase[iy, iz])
                writer.writerow(
                    {
                        "iy": iy,
                        "iz": iz,
                        "phase_code": 2 if is_fiber else 0,
                        "phase": "fiber" if is_fiber else "matrix",
                    }
                )


def _write_dataset_row(
    run_dir: Path,
    *,
    manifest: dict[str, Any],
    summary: dict[str, Any],
    layout: dict[str, Any],
    feature_path: Path,
) -> None:
    descriptors = _two_point_descriptors(feature_path)
    source_config = layout.get("config", {})
    effective_config = manifest.get("effective_composite_config", {})
    phase_quality = summary.get("phase_quality", {})
    row: dict[str, Any] = {
        "sample_id": Path(manifest["source_sve_dir"]).name,
        "abaqus_run_id": run_dir.name,
        "label_status": summary.get("status"),
        "abaqus_labels_available": bool(summary.get("abaqus_labels_available")),
        "target_vf": source_config.get("target_vf"),
        "source_raster_vf": layout.get("quality", {}).get("raster_vf"),
        "solver_raster_vf": phase_quality.get("solver_raster_vf"),
        "fiber_count": source_config.get("fiber_count"),
        "fiber_radius": layout.get("fiber_radius"),
        "minimum_surface_gap": layout.get("quality", {}).get("minimum_surface_gap"),
        "random_seed": source_config.get("random_seed"),
        "mesh_nx": phase_quality.get("mesh", {}).get("nx"),
        "mesh_ny": phase_quality.get("mesh", {}).get("ny"),
        "mesh_nz": phase_quality.get("mesh", {}).get("nz"),
        "fiber_e_mpa": effective_config.get("fiber_e"),
        "fiber_nu": effective_config.get("fiber_nu"),
        "matrix_e_mpa": effective_config.get("matrix_e"),
        "matrix_nu": effective_config.get("matrix_nu"),
        "macro_strain": effective_config.get("micro_load_strain"),
        "feature_vector_path": str(feature_path),
        **descriptors,
    }
    properties = summary.get("homogenized_properties", {})
    for key in ENGINEERING_CONSTANT_KEYS:
        row[key] = properties.get(key)
    row["pilot_training_label_ready"] = summary.get("quality_gates", {}).get(
        "pilot_training_label_ready", False
    )
    row["mesh_convergence_verified"] = summary.get("quality_gates", {}).get(
        "mesh_convergence_verified", False
    )
    row["statistical_convergence_verified"] = summary.get("quality_gates", {}).get(
        "statistical_convergence_verified", False
    )
    row["external_validation_available"] = summary.get("quality_gates", {}).get(
        "external_validation_available", False
    )
    row["production_training_label_ready"] = summary.get("quality_gates", {}).get(
        "production_training_label_ready", False
    )
    row["mesh_convergence_evidence"] = summary.get("mesh_convergence_evidence")
    row["mesh_convergence_evidence_scope"] = summary.get(
        "mesh_convergence_evidence_scope"
    )
    row["statistical_convergence_evidence"] = summary.get(
        "statistical_convergence_evidence"
    )
    row["external_validation_evidence"] = summary.get(
        "external_validation_evidence"
    )
    row["external_validation_benchmark_id"] = summary.get(
        "external_validation_benchmark_id"
    )
    row["external_validation_evidence_scope"] = summary.get(
        "external_validation_evidence_scope"
    )
    _write_json(run_dir / DATASET_ROW_FILE, row)
    with (run_dir / DATASET_CSV_FILE).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)


def _two_point_descriptors(feature_path: Path) -> dict[str, float | None]:
    if not feature_path.is_file():
        return {
            "s2_zero_lag": None,
            "s2_quarter_y": None,
            "s2_quarter_z": None,
            "s2_quarter_diagonal": None,
            "s2_mean": None,
        }
    with np.load(feature_path) as data:
        correlation = np.asarray(data["two_point_correlation"], dtype=float)
    if correlation.ndim != 2 or correlation.size == 0:
        return {}
    center_y = correlation.shape[0] // 2
    center_z = correlation.shape[1] // 2
    quarter_y = correlation.shape[0] // 4
    quarter_z = correlation.shape[1] // 4
    return {
        "s2_zero_lag": float(correlation[center_y, center_z]),
        "s2_quarter_y": float(
            correlation[(center_y + quarter_y) % correlation.shape[0], center_z]
        ),
        "s2_quarter_z": float(
            correlation[center_y, (center_z + quarter_z) % correlation.shape[1]]
        ),
        "s2_quarter_diagonal": float(
            correlation[
                (center_y + quarter_y) % correlation.shape[0],
                (center_z + quarter_z) % correlation.shape[1],
            ]
        ),
        "s2_mean": float(np.mean(correlation)),
    }


def _write_report(
    run_dir: Path,
    *,
    manifest: dict[str, Any],
    summary: dict[str, Any],
) -> None:
    mesh = manifest.get("mesh", {})
    gates = summary.get("quality_gates", {})
    properties = summary.get("homogenized_properties", {})
    property_lines = "\n".join(
        f"- {key}: `{_fmt(properties.get(key))}`" for key in ENGINEERING_CONSTANT_KEYS
    )
    if not properties:
        property_lines = "- 尚无 Abaqus 均匀化材料常数。"
    body = f"""# 随机周期 SVE Abaqus 标签报告

## 当前状态

- 状态：`{summary.get("status")}`
- Abaqus 标签可用：`{summary.get("abaqus_labels_available")}`
- 源 SVE：`{manifest.get("source_sve_dir")}`
- 求解目录：`{run_dir}`

## 显式微观模型

- 单元类型：`{mesh.get("element_type")}`
- 网格：`{mesh.get("nx")} x {mesh.get("ny")} x {mesh.get("nz")}`
- 单元总数：`{mesh.get("element_count")}`
- 纤维 / 基体单元：`{mesh.get("fiber_element_count")} / {mesh.get("matrix_element_count")}`
- 周期节点对：`{mesh.get("periodic_node_pair_count")}`
- 标量周期方程：`{mesh.get("scalar_equation_count")}`

该模型把随机圆纤维截面沿纤维方向挤出，纤维与基体分别占用真实有限元单元集合，并非先计算等效材料后再赋给整个 RVE。

## 六工况均匀化

`EXX`、`EYY`、`EZZ`、`GXY`、`GXZ`、`GYZ` 分别施加宏观应变跳量。ODB 后处理按 `IVOL` 对应力和应变积分点结果做体积平均，再重构 6 x 6 刚度矩阵。

{property_lines}

## 证据边界

- 显式两相网格可用：`{gates.get("explicit_two_phase_mesh_ready")}`
- 六个 Job 全部完成：`{gates.get("six_jobs_completed")}`
- 本构质量门通过：`{gates.get("constitutive_material_card_ready")}`
- 可作为试验性训练标签：`{gates.get("pilot_training_label_ready")}`
- 网格收敛已验证：`{gates.get("mesh_convergence_verified")}`
- 多随机种子统计收敛已验证：`{gates.get("statistical_convergence_verified")}`
- 外部验证可用：`{gates.get("external_validation_available")}`
- 外部验证基准：`{summary.get("external_validation_benchmark_id")}`
- 外部验证范围：`{summary.get("external_validation_evidence_scope")}`
- 可作为生产训练标签：`{gates.get("production_training_label_ready")}`

`solver_protocol` 范围只验证相同圆纤维周期均匀化算法，不等同于对当前材料体系进行实验标定。生产标签仍必须同时满足网格、统计和外部验证门。
"""
    (run_dir / REPORT_FILE).write_text(body, encoding="utf-8")


def _validate_config(config: PeriodicSVEAbaqusConfig) -> None:
    if config.transverse_elements < 8:
        raise ValueError("transverse_elements must be at least 8")
    if config.extrusion_elements < 1:
        raise ValueError("extrusion_elements must be positive")
    if config.extrusion_length <= 0.0:
        raise ValueError("extrusion_length must be positive")
    if not 0.0 < config.macro_strain <= 0.02:
        raise ValueError("macro_strain must be in (0, 0.02]")
    if config.fiber_e <= 0.0 or config.matrix_e <= 0.0:
        raise ValueError("elastic moduli must be positive")
    if not -0.99 < config.fiber_nu < 0.5:
        raise ValueError("fiber_nu must be in (-0.99, 0.5)")
    if not -0.99 < config.matrix_nu < 0.5:
        raise ValueError("matrix_nu must be in (-0.99, 0.5)")
    if config.cpus < 1:
        raise ValueError("cpus must be positive")


def _validated_run_dir(run_dir: Path | str) -> Path:
    root = Path(run_dir).expanduser().resolve()
    if not (root / MANIFEST_FILE).is_file():
        raise FileNotFoundError(f"Periodic SVE Abaqus manifest not found: {root}")
    return root


def _read_json(path: Path) -> dict[str, Any]:
    last_error: OSError | json.JSONDecodeError | None = None
    for _ in range(20):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError(f"JSON root must be an object: {path}")
            return payload
        except (OSError, json.JSONDecodeError) as exc:
            last_error = exc
            time.sleep(0.025)
    assert last_error is not None
    raise last_error


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(_json_ready(payload), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _replace_with_retry(temp, path)
    finally:
        temp.unlink(missing_ok=True)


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _unique_dir(root: Path, name: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(
        character if character.isalnum() or character in "-_" else "_"
        for character in name
    ).strip("_")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = root / f"{stamp}_{safe_name or 'elastic_pbc'}"
    suffix = 2
    while candidate.exists():
        candidate = root / f"{stamp}_{safe_name or 'elastic_pbc'}_{suffix}"
        suffix += 1
    return candidate


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _json_ready(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _fmt(value: Any) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, (int, float)):
        return f"{float(value):.6g}"
    return str(value)
