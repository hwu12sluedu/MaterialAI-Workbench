"""Resumable mesh-convergence studies for random periodic SVE labels."""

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

from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    apply_mesh_convergence_evidence,
    list_periodic_sve_abaqus_runs,
    load_periodic_sve_abaqus_run,
    prepare_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
)

PLAN_FILE = "mesh_convergence_plan.json"
RESULT_FILE = "mesh_convergence_result.json"
CSV_FILE = "mesh_convergence_results.csv"
REPORT_FILE = "mesh_convergence_report_cn.md"
PLOT_FILE = "mesh_convergence_plot.png"
TASK_FILE = "mesh_convergence_task.json"

ACTION_RUN_NEXT = "run_next_resolution"
ACTION_RUN_REMAINING = "run_remaining_resolutions"
ACTION_ANALYZE = "analyze_convergence"
CONVERGENCE_ACTIONS = (
    ACTION_RUN_NEXT,
    ACTION_RUN_REMAINING,
    ACTION_ANALYZE,
)
ACTIVE_TASK_STATES = {"queued", "running"}
TERMINAL_TASK_STATES = {"completed", "failed", "interrupted"}

ELASTIC_MODULUS_KEYS = ("E1", "E2", "E3", "G12", "G13", "G23")
POISSON_KEYS = ("nu12", "nu13", "nu23")

_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_STUDY_DIR: Path | None = None


@dataclass
class MeshConvergenceConfig:
    """Configuration for one controlled multi-resolution SVE study."""

    source_sve_dir: Path
    name: str = "mesh_convergence"
    output_dir: Path | None = None
    resolutions: tuple[int, ...] = (16, 24, 32, 48)
    extrusion_elements: int = 2
    macro_strain: float = 0.001
    fiber_e: float = 230_000.0
    fiber_nu: float = 0.20
    matrix_e: float = 3_500.0
    matrix_nu: float = 0.35
    cpus: int = 2
    modulus_tolerance_percent: float = 5.0
    poisson_absolute_tolerance: float = 0.02
    volume_fraction_tolerance: float = 0.01
    reuse_completed_runs: bool = True


@dataclass(frozen=True)
class MeshConvergenceStudy:
    """Current persistent state for a mesh-convergence study."""

    study_dir: Path
    plan_path: Path
    result_path: Path
    report_path: Path
    plot_path: Path
    levels: tuple[dict[str, Any], ...]
    completed_count: int
    remaining_count: int
    result: dict[str, Any]
    task: dict[str, Any]

    @property
    def total_levels(self) -> int:
        return len(self.levels)

    @property
    def task_is_active(self) -> bool:
        return self.task.get("status") in ACTIVE_TASK_STATES


def create_mesh_convergence_study(
    config: MeshConvergenceConfig,
) -> MeshConvergenceStudy:
    """Prepare all mesh levels and reuse matching solved labels when possible."""

    _validate_config(config)
    source_dir = Path(config.source_sve_dir).expanduser().resolve()
    if not (source_dir / "periodic_sve_layout.json").is_file():
        raise FileNotFoundError(f"Periodic SVE layout not found: {source_dir}")
    output_root = (
        Path(config.output_dir).expanduser().resolve()
        if config.output_dir is not None
        else source_dir / "convergence_studies"
    )
    study_dir = _unique_dir(output_root, config.name)
    runs_dir = study_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=False)

    levels: list[dict[str, Any]] = []
    for resolution in sorted(set(int(value) for value in config.resolutions)):
        reused = (
            _find_matching_completed_run(config, resolution)
            if config.reuse_completed_runs
            else None
        )
        if reused is not None:
            run = load_periodic_sve_abaqus_run(reused)
            status = "completed"
            reused_existing = True
        else:
            run = prepare_periodic_sve_abaqus(
                PeriodicSVEAbaqusConfig(
                    source_sve_dir=source_dir,
                    name=f"mesh_{resolution}",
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
            status = "prepared"
            reused_existing = False
        levels.append(
            {
                "resolution": resolution,
                "run_dir": str(run.run_dir),
                "status": status,
                "reused_existing_run": reused_existing,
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
        "levels": levels,
        "claim_boundary": (
            "Mesh convergence is verified only when all planned levels produce "
            "quality-gated Abaqus labels and the two finest levels satisfy the "
            "declared modulus, Poisson-ratio and phase-fraction tolerances."
        ),
    }
    _write_json(study_dir / PLAN_FILE, plan)
    return load_mesh_convergence_study(study_dir)


def list_mesh_convergence_studies(
    source_sve_dir: Path | str,
) -> list[Path]:
    """List valid studies for one random SVE, newest first."""

    root = (
        Path(source_sve_dir).expanduser().resolve()
        / "convergence_studies"
    )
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


def load_mesh_convergence_study(
    study_dir: Path | str,
) -> MeshConvergenceStudy:
    """Load robust progress and result state from disk."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    levels = tuple(dict(row) for row in plan.get("levels", []))
    completed = sum(row.get("status") == "completed" for row in levels)
    result = _read_json(root / RESULT_FILE, default={})
    return MeshConvergenceStudy(
        study_dir=root,
        plan_path=root / PLAN_FILE,
        result_path=root / RESULT_FILE,
        report_path=root / REPORT_FILE,
        plot_path=root / PLOT_FILE,
        levels=levels,
        completed_count=completed,
        remaining_count=max(0, len(levels) - completed),
        result=result,
        task=load_mesh_convergence_task_status(root),
    )


def run_mesh_convergence_study(
    study_dir: Path | str,
    *,
    max_levels: int | None = None,
    analyze: bool = True,
) -> MeshConvergenceStudy:
    """Run or resume prepared mesh levels and optionally analyze convergence."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    levels = list(plan.get("levels", []))
    processed = 0
    for row in levels:
        if row.get("status") == "completed":
            continue
        if max_levels is not None and processed >= max(0, int(max_levels)):
            break
        row.update(
            {
                "status": "running",
                "started_at": _now(),
                "finished_at": "",
                "error": "",
            }
        )
        _update_plan(root, plan, levels, status="running")
        try:
            run = solve_periodic_sve_abaqus(Path(row["run_dir"]))
            if not run.summary.get("abaqus_labels_available"):
                raise RuntimeError(
                    f"Resolution {row['resolution']} did not produce a "
                    "quality-gated Abaqus label."
                )
            row.update(
                {
                    "status": "completed",
                    "finished_at": _now(),
                    "label_status": run.summary.get("status"),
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
            _update_plan(root, plan, levels, status="failed")
            raise
        processed += 1
        _update_plan(root, plan, levels, status="running")

    completed = all(row.get("status") == "completed" for row in levels)
    _update_plan(
        root,
        plan,
        levels,
        status="ready_for_analysis" if completed else "partially_completed",
    )
    if analyze and completed:
        return analyze_mesh_convergence(root)
    return load_mesh_convergence_study(root)


def analyze_mesh_convergence(
    study_dir: Path | str,
) -> MeshConvergenceStudy:
    """Compare all levels, apply tolerances and promote the finest label."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    levels = sorted(
        (dict(row) for row in plan.get("levels", [])),
        key=lambda row: int(row["resolution"]),
    )
    if len(levels) < 2:
        raise ValueError("At least two mesh levels are required.")
    if not all(row.get("status") == "completed" for row in levels):
        raise ValueError("All planned mesh levels must be completed first.")

    rows: list[dict[str, Any]] = []
    for level in levels:
        run = load_periodic_sve_abaqus_run(level["run_dir"])
        if not run.summary.get("abaqus_labels_available"):
            raise ValueError(
                f"Resolution {level['resolution']} has no valid Abaqus label."
            )
        phase = run.summary.get("phase_quality", {})
        properties = run.summary.get("homogenized_properties", {})
        rows.append(
            {
                "resolution": int(level["resolution"]),
                "run_dir": str(run.run_dir),
                "reused_existing_run": bool(
                    level.get("reused_existing_run")
                ),
                "element_count": phase.get("mesh", {}).get("element_count"),
                "solver_raster_vf": phase.get("solver_raster_vf"),
                **{
                    key: float(properties[key])
                    for key in (*ELASTIC_MODULUS_KEYS, *POISSON_KEYS)
                },
            }
        )

    finest = rows[-1]
    for row in rows:
        for key in ELASTIC_MODULUS_KEYS:
            row[f"{key}_error_to_finest_percent"] = _relative_error_percent(
                row[key], finest[key]
            )
        for key in POISSON_KEYS:
            row[f"{key}_difference_to_finest"] = abs(
                row[key] - finest[key]
            )

    config = plan.get("config", {})
    penultimate = rows[-2]
    fine_modulus_errors = {
        key: _relative_error_percent(penultimate[key], finest[key])
        for key in ELASTIC_MODULUS_KEYS
    }
    fine_poisson_differences = {
        key: abs(penultimate[key] - finest[key]) for key in POISSON_KEYS
    }
    fine_vf_difference = abs(
        float(penultimate["solver_raster_vf"])
        - float(finest["solver_raster_vf"])
    )
    modulus_tolerance = float(
        config.get("modulus_tolerance_percent", 5.0)
    )
    poisson_tolerance = float(
        config.get("poisson_absolute_tolerance", 0.02)
    )
    vf_tolerance = float(config.get("volume_fraction_tolerance", 0.01))
    all_labels_valid = len(rows) == len(levels)
    modulus_pass = max(fine_modulus_errors.values()) <= modulus_tolerance
    poisson_pass = (
        max(fine_poisson_differences.values()) <= poisson_tolerance
    )
    vf_pass = fine_vf_difference <= vf_tolerance
    verified = bool(
        all_labels_valid and modulus_pass and poisson_pass and vf_pass
    )

    _write_results_csv(root / CSV_FILE, rows)
    _plot_convergence(root / PLOT_FILE, rows)
    result = {
        "schema_version": 1,
        "study_id": plan.get("study_id", root.name),
        "analyzed_at": _now(),
        "status": "converged" if verified else "not_converged",
        "mesh_convergence_verified": verified,
        "rows": rows,
        "finest_resolution": finest["resolution"],
        "promoted_run_dir": finest["run_dir"],
        "fine_pair": {
            "coarse_resolution": penultimate["resolution"],
            "fine_resolution": finest["resolution"],
            "modulus_relative_errors_percent": fine_modulus_errors,
            "poisson_absolute_differences": fine_poisson_differences,
            "volume_fraction_absolute_difference": fine_vf_difference,
        },
        "tolerances": {
            "modulus_relative_percent": modulus_tolerance,
            "poisson_absolute": poisson_tolerance,
            "volume_fraction_absolute": vf_tolerance,
        },
        "quality_gates": {
            "all_planned_levels_have_valid_labels": all_labels_valid,
            "fine_pair_moduli_within_tolerance": modulus_pass,
            "fine_pair_poisson_within_tolerance": poisson_pass,
            "fine_pair_volume_fraction_within_tolerance": vf_pass,
            "mesh_convergence_verified": verified,
        },
        "claim_boundary": (
            "Passing this study verifies mesh sensitivity for one SVE and one "
            "material parameter set. It does not provide experimental "
            "validation or statistical SVE convergence."
        ),
    }
    _write_json(root / RESULT_FILE, result)
    _write_report(root, plan=plan, result=result)
    promoted = apply_mesh_convergence_evidence(
        finest["run_dir"],
        evidence_path=root / RESULT_FILE,
        verified=verified,
        study_id=str(plan.get("study_id", root.name)),
    )
    result["promoted_label_quality_gates"] = promoted.summary.get(
        "quality_gates", {}
    )
    _write_json(root / RESULT_FILE, result)
    _update_plan(
        root,
        plan,
        levels,
        status="completed",
    )
    return load_mesh_convergence_study(root)


def load_mesh_convergence_task_status(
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
            "The desktop process ended before the convergence task completed. "
            "Completed mesh levels remain reusable."
        ),
    }
    _write_json(path, interrupted)
    return interrupted


def start_mesh_convergence_action(
    study_dir: Path | str,
    action: str,
) -> dict[str, Any]:
    """Start one guarded non-blocking study action."""

    global _ACTIVE_STUDY_DIR, _ACTIVE_THREAD

    if action not in CONVERGENCE_ACTIONS:
        raise ValueError(f"Unsupported convergence action: {action}")
    root = _validated_study_dir(study_dir)
    study = load_mesh_convergence_study(root)
    if study.task_is_active:
        raise RuntimeError("This convergence study already has an active task.")
    if action in {ACTION_RUN_NEXT, ACTION_RUN_REMAINING}:
        if study.remaining_count <= 0:
            raise ValueError("All planned mesh levels are already complete.")
    elif study.remaining_count > 0:
        raise ValueError("Complete all planned mesh levels before analysis.")

    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            active_name = (
                _ACTIVE_STUDY_DIR.name if _ACTIVE_STUDY_DIR else "unknown"
            )
            raise RuntimeError(
                f"Another convergence task is running: {active_name}"
            )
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
            name=f"mesh-convergence-{action}",
            daemon=True,
        )
        _ACTIVE_STUDY_DIR = root
        _ACTIVE_THREAD = thread
        thread.start()
    return status


def wait_for_mesh_convergence_task(
    study_dir: Path | str,
    *,
    timeout_seconds: float = 10.0,
    poll_seconds: float = 0.02,
) -> dict[str, Any]:
    """Wait for a background task in tests or command-line integrations."""

    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while time.monotonic() <= deadline:
        status = load_mesh_convergence_task_status(study_dir)
        if status.get("status") in TERMINAL_TASK_STATES:
            return status
        time.sleep(max(0.001, poll_seconds))
    raise TimeoutError(
        f"Mesh-convergence action did not finish within {timeout_seconds}s"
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
            study = run_mesh_convergence_study(
                root,
                max_levels=1,
                analyze=False,
            )
        elif action == ACTION_RUN_REMAINING:
            study = run_mesh_convergence_study(root, analyze=True)
        else:
            study = analyze_mesh_convergence(root)
        final = {
            **running,
            "status": "completed",
            "finished_at": _now(),
            "study_status": study.result.get("status")
            or _read_json(study.plan_path).get("status"),
            "mesh_convergence_verified": study.result.get(
                "mesh_convergence_verified"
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


def _find_matching_completed_run(
    config: MeshConvergenceConfig,
    resolution: int,
) -> Path | None:
    expected = {
        "transverse_elements": int(resolution),
        "extrusion_elements": int(config.extrusion_elements),
        "macro_strain": float(config.macro_strain),
        "fiber_e": float(config.fiber_e),
        "fiber_nu": float(config.fiber_nu),
        "matrix_e": float(config.matrix_e),
        "matrix_nu": float(config.matrix_nu),
    }
    for path in list_periodic_sve_abaqus_runs(config.source_sve_dir):
        try:
            run = load_periodic_sve_abaqus_run(path)
            manifest = _read_json(run.manifest_path)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if not run.summary.get("abaqus_labels_available"):
            continue
        candidate = manifest.get("config", {})
        if all(
            _values_match(candidate.get(key), value)
            for key, value in expected.items()
        ):
            return path
    return None


def _values_match(first: Any, second: Any) -> bool:
    if isinstance(second, float):
        try:
            return math.isclose(
                float(first),
                second,
                rel_tol=1.0e-12,
                abs_tol=1.0e-12,
            )
        except (TypeError, ValueError):
            return False
    try:
        return int(first) == int(second)
    except (TypeError, ValueError):
        return False


def _write_results_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _plot_convergence(path: Path, rows: list[dict[str, Any]]) -> None:
    resolutions = np.asarray([row["resolution"] for row in rows], dtype=float)
    figure, axes = plt.subplots(2, 3, figsize=(11.5, 6.8), sharex=True)
    for axis, key in zip(axes.flat, ELASTIC_MODULUS_KEYS):
        values = np.asarray([row[key] for row in rows], dtype=float)
        axis.plot(
            resolutions,
            values / values[-1],
            marker="o",
            color="#2457a6",
            linewidth=1.8,
        )
        axis.axhline(1.0, color="#616161", linewidth=0.9, linestyle="--")
        axis.set_title(key)
        axis.set_ylabel("Value / finest value")
        axis.grid(alpha=0.22)
    for axis in axes[-1, :]:
        axis.set_xlabel("Transverse elements")
    figure.suptitle("Random periodic SVE mesh convergence")
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def _write_report(
    root: Path,
    *,
    plan: dict[str, Any],
    result: dict[str, Any],
) -> None:
    pair = result.get("fine_pair", {})
    gates = result.get("quality_gates", {})
    rows = result.get("rows", [])
    table_lines = [
        "| 网格 | 单元数 | Vf | E1 | E2 | E3 | G12 | G13 | G23 |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        table_lines.append(
            "| {resolution} | {element_count} | {solver_raster_vf:.6f} | "
            "{E1:.2f} | {E2:.2f} | {E3:.2f} | {G12:.2f} | "
            "{G13:.2f} | {G23:.2f} |".format(**row)
        )
    modulus_lines = "\n".join(
        f"- {key}: `{value:.4f}%`"
        for key, value in pair.get(
            "modulus_relative_errors_percent", {}
        ).items()
    )
    poisson_lines = "\n".join(
        f"- {key}: `{value:.6f}`"
        for key, value in pair.get(
            "poisson_absolute_differences", {}
        ).items()
    )
    table_text = "\n".join(table_lines)
    body = f"""# 随机周期 SVE 网格收敛报告

## 研究对象

- 源 SVE：`{plan.get("source_sve_dir")}`
- 状态：`{result.get("status")}`
- 网格收敛通过：`{result.get("mesh_convergence_verified")}`
- 比较细网格：`{pair.get("coarse_resolution")} -> {pair.get("fine_resolution")}`

## Abaqus 结果

{table_text}

所有数值单位为 MPa，Vf 为求解器相图体积分数。

## 最细两级差异

弹性与剪切模量相对差：

{modulus_lines}

泊松比绝对差：

{poisson_lines}

- Vf 绝对差：`{pair.get("volume_fraction_absolute_difference")}`

## 判据

- 所有网格均有有效 Abaqus 标签：`{gates.get("all_planned_levels_have_valid_labels")}`
- 模量差满足阈值：`{gates.get("fine_pair_moduli_within_tolerance")}`
- 泊松比差满足阈值：`{gates.get("fine_pair_poisson_within_tolerance")}`
- Vf 差满足阈值：`{gates.get("fine_pair_volume_fraction_within_tolerance")}`

本报告只验证同一随机 SVE、同一组分材料参数下的网格敏感性。它不等于随机 SVE 统计收敛，也不替代实验或独立文献验证。
"""
    (root / REPORT_FILE).write_text(body, encoding="utf-8")


def _update_plan(
    root: Path,
    plan: dict[str, Any],
    levels: list[dict[str, Any]],
    *,
    status: str,
) -> None:
    plan.update(
        {
            "updated_at": _now(),
            "status": status,
            "levels": levels,
        }
    )
    _write_json(root / PLAN_FILE, plan)


def _relative_error_percent(value: float, reference: float) -> float:
    denominator = max(abs(float(reference)), 1.0e-12)
    return abs(float(value) - float(reference)) / denominator * 100.0


def _validate_config(config: MeshConvergenceConfig) -> None:
    resolutions = sorted(set(int(value) for value in config.resolutions))
    if len(resolutions) < 2:
        raise ValueError("At least two unique mesh resolutions are required.")
    if resolutions[0] < 8:
        raise ValueError("Mesh resolutions must be at least 8.")
    if config.extrusion_elements < 1:
        raise ValueError("extrusion_elements must be positive.")
    if config.modulus_tolerance_percent <= 0.0:
        raise ValueError("modulus_tolerance_percent must be positive.")
    if config.poisson_absolute_tolerance <= 0.0:
        raise ValueError("poisson_absolute_tolerance must be positive.")
    if config.volume_fraction_tolerance <= 0.0:
        raise ValueError("volume_fraction_tolerance must be positive.")


def _validated_study_dir(study_dir: Path | str) -> Path:
    root = Path(study_dir).expanduser().resolve()
    if not (root / PLAN_FILE).is_file():
        raise FileNotFoundError(f"Mesh-convergence plan not found: {root}")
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
    candidate = root / f"{stamp}_{safe_name or 'mesh_convergence'}"
    suffix = 2
    while candidate.exists():
        candidate = root / f"{stamp}_{safe_name or 'mesh_convergence'}_{suffix}"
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
