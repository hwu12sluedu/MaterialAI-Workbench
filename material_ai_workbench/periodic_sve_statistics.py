"""Resumable multi-realization statistics for periodic SVE Abaqus labels."""

from __future__ import annotations

import csv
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

import matplotlib

matplotlib.use("Agg", force=True)

import matplotlib.pyplot as plt
import numpy as np

from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
)
from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    apply_mesh_convergence_evidence,
    apply_statistical_convergence_evidence,
    load_periodic_sve_abaqus_run,
    prepare_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
)

PLAN_FILE = "sve_statistical_plan.json"
RESULT_FILE = "sve_statistical_result.json"
SAMPLE_CSV_FILE = "sve_statistical_samples.csv"
SUMMARY_CSV_FILE = "sve_statistical_summary.csv"
DATASET_CSV_FILE = "sve_training_dataset.csv"
REPORT_FILE = "sve_statistical_report_cn.md"
PLOT_FILE = "sve_statistical_convergence.png"
TASK_FILE = "sve_statistical_task.json"

ACTION_RUN_NEXT = "run_next_seed"
ACTION_RUN_REMAINING = "run_remaining_seeds"
ACTION_ANALYZE = "analyze_statistics"
STATISTICAL_ACTIONS = (
    ACTION_RUN_NEXT,
    ACTION_RUN_REMAINING,
    ACTION_ANALYZE,
)
ACTIVE_TASK_STATES = {"queued", "running"}
TERMINAL_TASK_STATES = {"completed", "failed", "interrupted"}

ELASTIC_MODULUS_KEYS = ("E1", "E2", "E3", "G12", "G13", "G23")
POISSON_KEYS = ("nu12", "nu13", "nu23")
PROPERTY_KEYS = (*ELASTIC_MODULUS_KEYS, *POISSON_KEYS)
STATISTIC_KEYS = (*PROPERTY_KEYS, "solver_raster_vf")

_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_STUDY_DIR: Path | None = None


@dataclass
class SVEStatisticalConfig:
    """Configuration for one controlled multi-seed SVE study."""

    source_sve_dir: Path
    mesh_convergence_result: Path
    random_seeds: tuple[int, ...]
    name: str = "sve_statistics"
    output_dir: Path | None = None
    transverse_elements: int | None = None
    extrusion_elements: int = 2
    macro_strain: float = 0.001
    fiber_e: float = 230_000.0
    fiber_nu: float = 0.20
    matrix_e: float = 3_500.0
    matrix_nu: float = 0.35
    cpus: int = 2
    minimum_samples: int = 5
    modulus_relative_ci_tolerance_percent: float = 10.0
    poisson_absolute_ci_tolerance: float = 0.02
    volume_fraction_absolute_ci_tolerance: float = 0.01
    reuse_source_realization: bool = True


@dataclass(frozen=True)
class SVEStatisticalStudy:
    """Current persistent state for a multi-seed statistical study."""

    study_dir: Path
    plan_path: Path
    result_path: Path
    report_path: Path
    plot_path: Path
    dataset_path: Path
    samples: tuple[dict[str, Any], ...]
    completed_count: int
    remaining_count: int
    result: dict[str, Any]
    task: dict[str, Any]

    @property
    def total_samples(self) -> int:
        return len(self.samples)

    @property
    def task_is_active(self) -> bool:
        return self.task.get("status") in ACTIVE_TASK_STATES


def create_sve_statistical_study(
    config: SVEStatisticalConfig,
) -> SVEStatisticalStudy:
    """Create all random realizations and prepare their Abaqus label runs."""

    _validate_config(config)
    source_dir = Path(config.source_sve_dir).expanduser().resolve()
    layout_path = source_dir / "periodic_sve_layout.json"
    if not layout_path.is_file():
        raise FileNotFoundError(f"Periodic SVE layout not found: {layout_path}")
    layout = _read_json(layout_path)
    source_config = layout.get("config", {})
    mesh_evidence_path = Path(config.mesh_convergence_result).expanduser().resolve()
    mesh_evidence = _validated_mesh_evidence(mesh_evidence_path)
    mesh_plan_path, mesh_plan = _validated_mesh_protocol(
        mesh_evidence_path,
        config=config,
        source_dir=source_dir,
    )
    evidence_resolution = int(mesh_evidence["finest_resolution"])
    resolution = (
        evidence_resolution
        if config.transverse_elements is None
        else int(config.transverse_elements)
    )
    if resolution != evidence_resolution:
        raise ValueError(
            "transverse_elements must match the verified finest mesh "
            f"resolution ({evidence_resolution})."
        )

    output_root = (
        Path(config.output_dir).expanduser().resolve()
        if config.output_dir is not None
        else source_dir / "statistical_studies"
    )
    study_dir = _unique_dir(output_root, config.name)
    sves_dir = study_dir / "sves"
    runs_dir = study_dir / "runs"
    sves_dir.mkdir(parents=True, exist_ok=False)
    runs_dir.mkdir(parents=True, exist_ok=False)

    source_seed = int(source_config.get("random_seed", -1))
    seeds = tuple(dict.fromkeys(int(seed) for seed in config.random_seeds))
    samples: list[dict[str, Any]] = []
    for sample_index, seed in enumerate(seeds, start=1):
        reused_source = bool(config.reuse_source_realization and seed == source_seed)
        if reused_source:
            sve_dir = source_dir
            run_dir = Path(mesh_evidence["promoted_run_dir"]).resolve()
            run = load_periodic_sve_abaqus_run(run_dir)
            if not run.summary.get("abaqus_labels_available"):
                raise ValueError(
                    "The promoted mesh-convergence run has no valid Abaqus " "label."
                )
            apply_mesh_convergence_evidence(
                run_dir,
                evidence_path=mesh_evidence_path,
                verified=True,
                study_id=str(mesh_evidence.get("study_id", "")),
                scope="sample_specific",
            )
            status = "completed"
        else:
            generated = generate_periodic_sve(
                PeriodicSVEConfig(
                    name=f"seed_{seed}",
                    output_dir=sves_dir,
                    target_vf=float(source_config.get("target_vf", 0.30)),
                    fiber_count=int(source_config.get("fiber_count", 20)),
                    cell_size=float(source_config.get("cell_size", 1.0)),
                    minimum_gap=float(source_config.get("minimum_gap", 0.002)),
                    raster_size=int(source_config.get("raster_size", 128)),
                    random_seed=seed,
                    max_attempts_per_fiber=int(
                        source_config.get("max_attempts_per_fiber", 20_000)
                    ),
                )
            )
            sve_dir = generated.run_dir
            prepared = prepare_periodic_sve_abaqus(
                PeriodicSVEAbaqusConfig(
                    source_sve_dir=sve_dir,
                    name=f"seed_{seed}_mesh_{resolution}",
                    output_dir=runs_dir,
                    transverse_elements=resolution,
                    extrusion_elements=config.extrusion_elements,
                    macro_strain=config.macro_strain,
                    fiber_e=config.fiber_e,
                    fiber_nu=config.fiber_nu,
                    matrix_e=config.matrix_e,
                    matrix_nu=config.matrix_nu,
                    cpus=config.cpus,
                )
            )
            run_dir = prepared.run_dir
            status = "prepared"
        samples.append(
            {
                "sample_index": sample_index,
                "random_seed": seed,
                "sve_dir": str(sve_dir),
                "run_dir": str(run_dir),
                "status": status,
                "reused_source_realization": reused_source,
                "started_at": "",
                "finished_at": _now() if status == "completed" else "",
                "error": "",
            }
        )

    plan = {
        "schema_version": 1,
        "study_id": study_dir.name,
        "created_at": _now(),
        "updated_at": _now(),
        "status": "prepared",
        "config": _json_ready(asdict(config)),
        "source_sve_dir": str(source_dir),
        "source_layout": str(layout_path),
        "source_generator_config": source_config,
        "mesh_convergence_result": str(mesh_evidence_path),
        "mesh_convergence_plan": str(mesh_plan_path),
        "mesh_convergence_study_id": mesh_evidence.get("study_id"),
        "mesh_convergence_protocol": mesh_plan.get("config", {}),
        "verified_mesh_resolution": resolution,
        "samples": samples,
        "claim_boundary": (
            "Statistical convergence is verified only when every planned "
            "realization has a quality-gated Abaqus label, uses the verified "
            "mesh protocol, and the 95% confidence-interval half widths satisfy "
            "the declared tolerances. This is not external validation."
        ),
    }
    _write_json(study_dir / PLAN_FILE, plan)
    return load_sve_statistical_study(study_dir)


def list_sve_statistical_studies(
    source_sve_dir: Path | str,
) -> list[Path]:
    """List valid statistical studies for one template SVE, newest first."""

    root = Path(source_sve_dir).expanduser().resolve() / "statistical_studies"
    if not root.is_dir():
        return []
    studies = [
        path
        for path in root.iterdir()
        if path.is_dir() and (path / PLAN_FILE).is_file()
    ]
    return sorted(
        studies,
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )


def load_sve_statistical_study(
    study_dir: Path | str,
) -> SVEStatisticalStudy:
    """Load progress, result and background state from disk."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    samples = tuple(dict(row) for row in plan.get("samples", []))
    completed = sum(row.get("status") == "completed" for row in samples)
    return SVEStatisticalStudy(
        study_dir=root,
        plan_path=root / PLAN_FILE,
        result_path=root / RESULT_FILE,
        report_path=root / REPORT_FILE,
        plot_path=root / PLOT_FILE,
        dataset_path=root / DATASET_CSV_FILE,
        samples=samples,
        completed_count=completed,
        remaining_count=max(0, len(samples) - completed),
        result=_read_json(root / RESULT_FILE, default={}),
        task=load_sve_statistical_task_status(root),
    )


def run_sve_statistical_study(
    study_dir: Path | str,
    *,
    max_samples: int | None = None,
    analyze: bool = True,
) -> SVEStatisticalStudy:
    """Run or resume planned seed realizations and optionally analyze them."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    samples = list(plan.get("samples", []))
    mesh_evidence_path = Path(plan["mesh_convergence_result"])
    processed = 0
    for row in samples:
        if row.get("status") == "completed":
            continue
        if max_samples is not None and processed >= max(0, int(max_samples)):
            break
        row.update(
            {
                "status": "running",
                "started_at": _now(),
                "finished_at": "",
                "error": "",
            }
        )
        _update_plan(root, plan, samples, status="running")
        try:
            run = solve_periodic_sve_abaqus(Path(row["run_dir"]))
            if not run.summary.get("abaqus_labels_available"):
                raise RuntimeError(
                    f"Seed {row['random_seed']} did not produce a "
                    "quality-gated Abaqus label."
                )
            promoted = apply_mesh_convergence_evidence(
                run.run_dir,
                evidence_path=mesh_evidence_path,
                verified=True,
                study_id=str(plan.get("mesh_convergence_study_id", "")),
                scope="representative_protocol",
            )
            if not promoted.summary.get("quality_gates", {}).get(
                "mesh_convergence_verified"
            ):
                raise RuntimeError(
                    f"Seed {row['random_seed']} did not receive valid mesh "
                    "protocol evidence."
                )
            row.update(
                {
                    "status": "completed",
                    "finished_at": _now(),
                    "label_status": promoted.summary.get("status"),
                }
            )
        except Exception as exc:
            row.update(
                {
                    "status": "failed",
                    "finished_at": _now(),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            _update_plan(root, plan, samples, status="failed")
            raise
        processed += 1
        _update_plan(root, plan, samples, status="running")

    completed = all(row.get("status") == "completed" for row in samples)
    _update_plan(
        root,
        plan,
        samples,
        status="ready_for_analysis" if completed else "partially_completed",
    )
    if analyze and completed:
        return analyze_sve_statistics(root)
    return load_sve_statistical_study(root)


def analyze_sve_statistics(
    study_dir: Path | str,
) -> SVEStatisticalStudy:
    """Evaluate 95% confidence intervals and attach ensemble evidence."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    samples = sorted(
        (dict(row) for row in plan.get("samples", [])),
        key=lambda row: int(row["sample_index"]),
    )
    if not samples:
        raise ValueError("The statistical study contains no samples.")
    if not all(row.get("status") == "completed" for row in samples):
        raise ValueError("All planned seed realizations must be completed first.")

    rows: list[dict[str, Any]] = []
    for sample in samples:
        run = load_periodic_sve_abaqus_run(sample["run_dir"])
        gates = run.summary.get("quality_gates", {})
        if not run.summary.get("abaqus_labels_available"):
            raise ValueError(f"Seed {sample['random_seed']} has no valid Abaqus label.")
        phase = run.summary.get("phase_quality", {})
        properties = run.summary.get("homogenized_properties", {})
        rows.append(
            {
                "sample_index": int(sample["sample_index"]),
                "random_seed": int(sample["random_seed"]),
                "sve_dir": str(sample["sve_dir"]),
                "run_dir": str(run.run_dir),
                "reused_source_realization": bool(
                    sample.get("reused_source_realization")
                ),
                "mesh_convergence_verified": bool(
                    gates.get("mesh_convergence_verified")
                ),
                "solver_raster_vf": float(phase["solver_raster_vf"]),
                **{key: float(properties[key]) for key in PROPERTY_KEYS},
            }
        )

    config = plan.get("config", {})
    minimum_samples = int(config.get("minimum_samples", 5))
    modulus_tolerance = float(config.get("modulus_relative_ci_tolerance_percent", 10.0))
    poisson_tolerance = float(config.get("poisson_absolute_ci_tolerance", 0.02))
    vf_tolerance = float(config.get("volume_fraction_absolute_ci_tolerance", 0.01))
    statistics = {
        key: _sample_statistics([float(row[key]) for row in rows])
        for key in STATISTIC_KEYS
    }
    all_labels_valid = len(rows) == len(samples)
    all_mesh_verified = all(row["mesh_convergence_verified"] for row in rows)
    sample_count_pass = len(rows) >= minimum_samples
    modulus_pass = (
        max(
            statistics[key]["relative_ci95_half_width_percent"]
            for key in ELASTIC_MODULUS_KEYS
        )
        <= modulus_tolerance
    )
    poisson_pass = (
        max(statistics[key]["ci95_half_width"] for key in POISSON_KEYS)
        <= poisson_tolerance
    )
    vf_pass = statistics["solver_raster_vf"]["ci95_half_width"] <= vf_tolerance
    verified = bool(
        all_labels_valid
        and all_mesh_verified
        and sample_count_pass
        and modulus_pass
        and poisson_pass
        and vf_pass
    )

    _write_sample_csv(root / SAMPLE_CSV_FILE, rows)
    _write_summary_csv(root / SUMMARY_CSV_FILE, statistics)
    _plot_statistical_convergence(root / PLOT_FILE, rows)
    result = {
        "schema_version": 1,
        "study_id": plan.get("study_id", root.name),
        "analyzed_at": _now(),
        "status": "converged" if verified else "not_converged",
        "statistical_convergence_verified": verified,
        "sample_count": len(rows),
        "rows": rows,
        "statistics": statistics,
        "tolerances": {
            "minimum_samples": minimum_samples,
            "modulus_relative_ci95_half_width_percent": modulus_tolerance,
            "poisson_absolute_ci95_half_width": poisson_tolerance,
            "volume_fraction_absolute_ci95_half_width": vf_tolerance,
        },
        "quality_gates": {
            "all_planned_samples_have_valid_labels": all_labels_valid,
            "all_samples_use_verified_mesh_protocol": all_mesh_verified,
            "minimum_sample_count_reached": sample_count_pass,
            "modulus_confidence_intervals_within_tolerance": modulus_pass,
            "poisson_confidence_intervals_within_tolerance": poisson_pass,
            "volume_fraction_confidence_interval_within_tolerance": vf_pass,
            "statistical_convergence_verified": verified,
        },
        "paths": {
            "sample_csv": str(root / SAMPLE_CSV_FILE),
            "summary_csv": str(root / SUMMARY_CSV_FILE),
            "training_dataset_csv": str(root / DATASET_CSV_FILE),
            "plot": str(root / PLOT_FILE),
            "report": str(root / REPORT_FILE),
        },
        "claim_boundary": (
            "Passing this study supports statistical stability of the mean "
            "elastic labels for the declared generator, material system and "
            "mesh protocol. It does not prove agreement with experiments, "
            "different fiber architectures or nonlinear failure behavior."
        ),
    }
    _write_json(root / RESULT_FILE, result)

    promoted_gates: list[dict[str, Any]] = []
    for row in rows:
        promoted = apply_statistical_convergence_evidence(
            row["run_dir"],
            evidence_path=root / RESULT_FILE,
            verified=verified,
            study_id=str(result["study_id"]),
        )
        promoted_gates.append(
            {
                "random_seed": row["random_seed"],
                "quality_gates": promoted.summary.get("quality_gates", {}),
            }
        )
    _write_training_dataset(root / DATASET_CSV_FILE, rows, result)
    result["promoted_label_quality_gates"] = promoted_gates
    _write_json(root / RESULT_FILE, result)
    _write_report(root, plan=plan, result=result)
    _update_plan(root, plan, samples, status="completed")
    return load_sve_statistical_study(root)


def load_sve_statistical_task_status(
    study_dir: Path | str,
) -> dict[str, Any]:
    """Load background state and mark stale in-progress tasks interrupted."""

    root = _validated_study_dir(study_dir)
    path = root / TASK_FILE
    status = _read_json(path, default={"status": "idle"})
    if status.get("status") not in ACTIVE_TASK_STATES:
        return status
    with _BACKGROUND_LOCK:
        matches = bool(
            _ACTIVE_THREAD is not None
            and _ACTIVE_THREAD.is_alive()
            and _ACTIVE_STUDY_DIR == root
        )
    if matches:
        return status
    interrupted = {
        **status,
        "status": "interrupted",
        "finished_at": _now(),
        "error": (
            "The desktop process ended before the statistical task completed. "
            "Completed seed realizations remain reusable."
        ),
    }
    _write_json(path, interrupted)
    return interrupted


def start_sve_statistical_action(
    study_dir: Path | str,
    action: str,
) -> dict[str, Any]:
    """Start one guarded non-blocking statistical-study action."""

    global _ACTIVE_STUDY_DIR, _ACTIVE_THREAD

    if action not in STATISTICAL_ACTIONS:
        raise ValueError(f"Unsupported statistical action: {action}")
    root = _validated_study_dir(study_dir)
    study = load_sve_statistical_study(root)
    if study.task_is_active:
        raise RuntimeError("This statistical study already has an active task.")
    if action in {ACTION_RUN_NEXT, ACTION_RUN_REMAINING}:
        if study.remaining_count <= 0:
            raise ValueError("All planned seed realizations are complete.")
    elif study.remaining_count > 0:
        raise ValueError("Complete all seed realizations before analysis.")

    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            active_name = _ACTIVE_STUDY_DIR.name if _ACTIVE_STUDY_DIR else "unknown"
            raise RuntimeError(f"Another statistical task is running: {active_name}")
        status = {
            "schema_version": 1,
            "task_id": uuid.uuid4().hex,
            "action": action,
            "status": "queued",
            "study_dir": str(root),
            "created_at": _now(),
            "started_at": "",
            "finished_at": "",
            "error": "",
        }
        _write_json(root / TASK_FILE, status)
        thread = threading.Thread(
            target=_run_background_action,
            args=(root, action, status),
            name=f"sve-statistics-{action}",
            daemon=True,
        )
        _ACTIVE_STUDY_DIR = root
        _ACTIVE_THREAD = thread
        thread.start()
    return status


def wait_for_sve_statistical_task(
    study_dir: Path | str,
    *,
    timeout_seconds: float = 10.0,
    poll_seconds: float = 0.02,
) -> dict[str, Any]:
    """Wait for a background task in tests or command-line integrations."""

    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while time.monotonic() <= deadline:
        status = load_sve_statistical_task_status(study_dir)
        if status.get("status") in TERMINAL_TASK_STATES:
            return status
        time.sleep(max(0.001, poll_seconds))
    raise TimeoutError(
        f"SVE statistical action did not finish within {timeout_seconds}s"
    )


def _run_background_action(
    root: Path,
    action: str,
    initial_status: dict[str, Any],
) -> None:
    global _ACTIVE_STUDY_DIR, _ACTIVE_THREAD

    running = {
        **initial_status,
        "status": "running",
        "started_at": _now(),
    }
    _write_json(root / TASK_FILE, running)
    try:
        if action == ACTION_RUN_NEXT:
            study = run_sve_statistical_study(
                root,
                max_samples=1,
                analyze=False,
            )
        elif action == ACTION_RUN_REMAINING:
            study = run_sve_statistical_study(root, analyze=True)
        else:
            study = analyze_sve_statistics(root)
        final = {
            **running,
            "status": "completed",
            "finished_at": _now(),
            "study_status": study.result.get("status")
            or _read_json(study.plan_path).get("status"),
            "statistical_convergence_verified": study.result.get(
                "statistical_convergence_verified"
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
            if _ACTIVE_STUDY_DIR == root:
                _ACTIVE_STUDY_DIR = None
                _ACTIVE_THREAD = None


def _sample_statistics(values: list[float]) -> dict[str, float | int]:
    array = np.asarray(values, dtype=float)
    count = int(array.size)
    if count == 0 or not np.all(np.isfinite(array)):
        raise ValueError("Statistical values must be finite and non-empty.")
    mean = float(np.mean(array))
    standard_deviation = float(np.std(array, ddof=1)) if count > 1 else 0.0
    standard_error = standard_deviation / math.sqrt(count) if count > 1 else 0.0
    t_critical = _student_t_975(max(1, count - 1)) if count > 1 else 0.0
    ci_half_width = t_critical * standard_error
    denominator = max(abs(mean), 1.0e-12)
    half_count = max(1, count // 2)
    first_half_mean = float(np.mean(array[:half_count]))
    return {
        "count": count,
        "mean": mean,
        "standard_deviation": standard_deviation,
        "coefficient_of_variation_percent": (standard_deviation / denominator * 100.0),
        "standard_error": standard_error,
        "t_critical_95": t_critical,
        "ci95_lower": mean - ci_half_width,
        "ci95_upper": mean + ci_half_width,
        "ci95_half_width": ci_half_width,
        "relative_ci95_half_width_percent": (ci_half_width / denominator * 100.0),
        "first_half_mean": first_half_mean,
        "first_half_to_final_mean_difference_percent": (
            abs(first_half_mean - mean) / denominator * 100.0
        ),
    }


def _student_t_975(degrees_of_freedom: int) -> float:
    table = (
        12.706,
        4.303,
        3.182,
        2.776,
        2.571,
        2.447,
        2.365,
        2.306,
        2.262,
        2.228,
        2.201,
        2.179,
        2.160,
        2.145,
        2.131,
        2.120,
        2.110,
        2.101,
        2.093,
        2.086,
        2.080,
        2.074,
        2.069,
        2.064,
        2.060,
        2.056,
        2.052,
        2.048,
        2.045,
        2.042,
    )
    if degrees_of_freedom <= len(table):
        return table[max(1, degrees_of_freedom) - 1]
    if degrees_of_freedom <= 40:
        return 2.021
    if degrees_of_freedom <= 60:
        return 2.000
    if degrees_of_freedom <= 120:
        return 1.980
    return 1.960


def _write_sample_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    _write_csv(path, rows)


def _write_summary_csv(
    path: Path,
    statistics: dict[str, dict[str, float | int]],
) -> None:
    rows = [{"quantity": key, **values} for key, values in statistics.items()]
    _write_csv(path, rows)


def _write_training_dataset(
    path: Path,
    rows: list[dict[str, Any]],
    result: dict[str, Any],
) -> None:
    dataset_rows: list[dict[str, Any]] = []
    for row in rows:
        run = load_periodic_sve_abaqus_run(row["run_dir"])
        label = _read_json(run.dataset_row_path)
        dataset_rows.append(
            {
                **label,
                "statistical_study_id": result["study_id"],
                "statistical_sample_index": row["sample_index"],
                "statistical_convergence_verified": result[
                    "statistical_convergence_verified"
                ],
            }
        )
    _write_csv(path, dataset_rows)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _plot_statistical_convergence(
    path: Path,
    rows: list[dict[str, Any]],
) -> None:
    sample_counts = np.arange(1, len(rows) + 1)
    figure, axes = plt.subplots(3, 1, figsize=(10.5, 10.5), sharex=True)
    for key in ELASTIC_MODULUS_KEYS:
        values = np.asarray([row[key] for row in rows], dtype=float)
        cumulative = np.cumsum(values) / sample_counts
        final_mean = cumulative[-1]
        axes[0].plot(
            sample_counts,
            cumulative / final_mean * 100.0,
            marker="o",
            label=key,
        )
    axes[0].axhline(100.0, color="#303030", linewidth=1.0)
    axes[0].set_ylabel("Cumulative mean / final mean (%)")
    axes[0].legend(ncol=3)
    axes[0].grid(alpha=0.25)

    for key in POISSON_KEYS:
        values = np.asarray([row[key] for row in rows], dtype=float)
        cumulative = np.cumsum(values) / sample_counts
        axes[1].plot(sample_counts, cumulative, marker="o", label=key)
    axes[1].set_ylabel("Cumulative Poisson ratio")
    axes[1].legend(ncol=3)
    axes[1].grid(alpha=0.25)

    vf_values = np.asarray(
        [row["solver_raster_vf"] for row in rows],
        dtype=float,
    )
    axes[2].plot(
        sample_counts,
        np.cumsum(vf_values) / sample_counts,
        marker="o",
        color="#2d7d46",
        label="solver raster Vf",
    )
    axes[2].set_xlabel("Completed random realizations")
    axes[2].set_ylabel("Cumulative volume fraction")
    axes[2].legend()
    axes[2].grid(alpha=0.25)
    figure.suptitle("Random periodic SVE statistical convergence")
    figure.tight_layout()
    figure.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(figure)


def _write_report(
    root: Path,
    *,
    plan: dict[str, Any],
    result: dict[str, Any],
) -> None:
    stats = result.get("statistics", {})
    gates = result.get("quality_gates", {})
    tolerances = result.get("tolerances", {})
    table_lines = [
        "| 量 | 均值 | 标准差 | CV (%) | 95% CI 半宽 | 相对半宽 (%) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key in STATISTIC_KEYS:
        row = stats.get(key, {})
        table_lines.append(
            f"| {key} | {_fmt(row.get('mean'))} | "
            f"{_fmt(row.get('standard_deviation'))} | "
            f"{_fmt(row.get('coefficient_of_variation_percent'))} | "
            f"{_fmt(row.get('ci95_half_width'))} | "
            f"{_fmt(row.get('relative_ci95_half_width_percent'))} |"
        )
    body = f"""# 随机周期 SVE 多种子统计收敛报告

## 研究目的

固定材料参数、纤维体积分数生成规则和已验证网格分辨率，仅改变随机种子，
检查 Abaqus 均匀化工程常数的样本均值与 95% 置信区间是否稳定。

- 研究目录：`{root}`
- 模板 SVE：`{plan.get("source_sve_dir")}`
- 网格证据：`{plan.get("mesh_convergence_result")}`
- 使用网格：`{plan.get("verified_mesh_resolution")}`
- 样本数量：`{result.get("sample_count")}`
- 结论：`{result.get("status")}`
- 统计收敛通过：`{result.get("statistical_convergence_verified")}`

## 统计结果

{chr(10).join(table_lines)}

模量单位为 MPa；泊松比与 Vf 无量纲。置信区间使用双侧 95% Student t 区间。

## 预声明门槛

- 最少样本数：`{tolerances.get("minimum_samples")}`
- 模量相对 95% CI 半宽：`{tolerances.get("modulus_relative_ci95_half_width_percent")}%`
- 泊松比绝对 95% CI 半宽：`{tolerances.get("poisson_absolute_ci95_half_width")}`
- Vf 绝对 95% CI 半宽：`{tolerances.get("volume_fraction_absolute_ci95_half_width")}`

## 质量门

- 全部样本获得有效 Abaqus 标签：`{gates.get("all_planned_samples_have_valid_labels")}`
- 全部样本使用已验证网格协议：`{gates.get("all_samples_use_verified_mesh_protocol")}`
- 达到最少样本数：`{gates.get("minimum_sample_count_reached")}`
- 模量置信区间通过：`{gates.get("modulus_confidence_intervals_within_tolerance")}`
- 泊松比置信区间通过：`{gates.get("poisson_confidence_intervals_within_tolerance")}`
- Vf 置信区间通过：`{gates.get("volume_fraction_confidence_interval_within_tolerance")}`

## 证据边界

本研究证明的是当前随机生成器、材料参数和网格协议下，线弹性均匀化均值的统计稳定性。
它不等于实验验证，也不能外推到不同铺层、编织结构、界面损伤或非线性失效。
因此即使本研究通过，缺少独立实验或文献对照时，
`production_training_label_ready` 仍保持为 `false`。
"""
    (root / REPORT_FILE).write_text(body, encoding="utf-8")


def _validated_mesh_evidence(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Mesh-convergence result not found: {path}")
    evidence = _read_json(path)
    if not evidence.get("mesh_convergence_verified"):
        raise ValueError("Mesh-convergence evidence has not passed.")
    if int(evidence.get("finest_resolution", 0)) < 8:
        raise ValueError("Mesh-convergence evidence has no valid resolution.")
    promoted = Path(str(evidence.get("promoted_run_dir", "")))
    if not promoted.is_dir():
        raise FileNotFoundError(f"Promoted mesh-convergence run not found: {promoted}")
    return evidence


def _validated_mesh_protocol(
    evidence_path: Path,
    *,
    config: SVEStatisticalConfig,
    source_dir: Path,
) -> tuple[Path, dict[str, Any]]:
    plan_path = evidence_path.parent / "mesh_convergence_plan.json"
    if not plan_path.is_file():
        raise FileNotFoundError(
            f"Mesh-convergence plan not found beside result: {plan_path}"
        )
    plan = _read_json(plan_path)
    planned_source = Path(str(plan.get("source_sve_dir", ""))).resolve()
    if planned_source != source_dir:
        raise ValueError("Mesh-convergence evidence belongs to a different source SVE.")
    protocol = plan.get("config", {})
    expected = {
        "extrusion_elements": int(config.extrusion_elements),
        "macro_strain": float(config.macro_strain),
        "fiber_e": float(config.fiber_e),
        "fiber_nu": float(config.fiber_nu),
        "matrix_e": float(config.matrix_e),
        "matrix_nu": float(config.matrix_nu),
    }
    mismatches = [
        key
        for key, value in expected.items()
        if not _values_match(protocol.get(key), value)
    ]
    if mismatches:
        raise ValueError(
            "Statistical-study parameters do not match the verified mesh "
            f"protocol: {', '.join(mismatches)}"
        )
    return plan_path, plan


def _values_match(first: Any, second: int | float) -> bool:
    try:
        if isinstance(second, float):
            return math.isclose(
                float(first),
                second,
                rel_tol=1.0e-12,
                abs_tol=1.0e-12,
            )
        return int(first) == second
    except (TypeError, ValueError):
        return False


def _validate_config(config: SVEStatisticalConfig) -> None:
    seeds = tuple(dict.fromkeys(int(seed) for seed in config.random_seeds))
    if len(seeds) < 2:
        raise ValueError("At least two unique random seeds are required.")
    if config.minimum_samples < 2:
        raise ValueError("minimum_samples must be at least 2.")
    if len(seeds) < config.minimum_samples:
        raise ValueError("random_seeds must contain at least minimum_samples entries.")
    if config.transverse_elements is not None and config.transverse_elements < 8:
        raise ValueError("transverse_elements must be at least 8.")
    if config.extrusion_elements < 1:
        raise ValueError("extrusion_elements must be positive.")
    if config.modulus_relative_ci_tolerance_percent <= 0.0:
        raise ValueError("modulus_relative_ci_tolerance_percent must be positive.")
    if config.poisson_absolute_ci_tolerance <= 0.0:
        raise ValueError("poisson_absolute_ci_tolerance must be positive.")
    if config.volume_fraction_absolute_ci_tolerance <= 0.0:
        raise ValueError("volume_fraction_absolute_ci_tolerance must be positive.")


def _update_plan(
    root: Path,
    plan: dict[str, Any],
    samples: list[dict[str, Any]],
    *,
    status: str,
) -> None:
    plan.update(
        {
            "updated_at": _now(),
            "status": status,
            "samples": samples,
        }
    )
    _write_json(root / PLAN_FILE, plan)


def _validated_study_dir(study_dir: Path | str) -> Path:
    root = Path(study_dir).expanduser().resolve()
    if not (root / PLAN_FILE).is_file():
        raise FileNotFoundError(f"SVE statistical plan not found: {root}")
    return root


def _read_json(
    path: Path,
    *,
    default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not path.is_file():
        return dict(default or {})
    last_error: Exception | None = None
    for _ in range(4):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else dict(default or {})
        except (OSError, json.JSONDecodeError) as exc:
            last_error = exc
            time.sleep(0.03)
    if default is not None:
        return dict(default)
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


def _unique_dir(root: Path, name: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(
        char if char.isalnum() or char in "-_" else "_" for char in name
    ).strip("_")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = root / f"{stamp}_{safe_name or 'sve_statistics'}"
    suffix = 2
    while candidate.exists():
        candidate = root / (f"{stamp}_{safe_name or 'sve_statistics'}_{suffix}")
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
    if isinstance(value, np.generic):
        return value.item()
    return value


def _fmt(value: Any) -> str:
    try:
        return f"{float(value):.6g}"
    except (TypeError, ValueError):
        return str(value)
