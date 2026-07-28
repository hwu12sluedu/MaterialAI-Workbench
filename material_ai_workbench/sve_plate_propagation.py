"""Propagate unseen SVE surrogate cards through a 3D plate-with-hole model."""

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

from material_ai_workbench.composite_workflow import (
    CompositePlateConfig,
    run_abaqus_build,
    write_abaqus_build_script,
    write_material_card,
    write_odb_postprocess_script,
)
from material_ai_workbench.config import (
    ABAQUS_BAT,
    ABAQUS_SMAPYTHON,
    WORKSPACE_ROOT,
)
from material_ai_workbench.rve_homogenization import (
    ENGINEERING_CONSTANT_KEYS,
    HomogenizationDataError,
    orthotropic_stiffness_from_engineering_constants,
)
from material_ai_workbench.sve_parameter_surrogate import (
    DATASET_FILE,
    CHALLENGE_FILE,
    load_sve_parameter_study,
)

PLATE_PROPAGATION_ROOT = WORKSPACE_ROOT / "sve_plate_propagations"
PLAN_FILE = "sve_plate_propagation_plan.json"
RESULT_FILE = "sve_plate_propagation_result.json"
COMPARISON_FILE = "sve_plate_propagation_comparison.csv"
REPORT_FILE = "sve_plate_propagation_report_cn.md"
PLOT_FILE = "sve_plate_propagation_comparison.png"
TASK_FILE = "sve_plate_propagation_task.json"

ACTION_RUN_NEXT = "run_next_case"
ACTION_RUN_REMAINING = "run_remaining_cases"
ACTION_ANALYZE = "analyze"
PLATE_ACTIONS = (ACTION_RUN_NEXT, ACTION_RUN_REMAINING, ACTION_ANALYZE)
ACTIVE_TASK_STATES = {"queued", "running"}

RESPONSE_METRICS = (
    "max_mises_near_hole_mpa",
    "max_mises_mpa",
    "max_axial_displacement",
    "max_displacement",
    "reaction_force_x_magnitude",
)
PRIMARY_RESPONSE_METRICS = (
    "max_mises_near_hole_mpa",
    "reaction_force_x_magnitude",
    "max_displacement",
)

_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_RUN_DIR: Path | None = None


@dataclass
class SVEPlatePropagationConfig:
    """Configuration for paired truth/surrogate structural validation."""

    parameter_study_dir: Path
    name: str = "unseen_sve_plate_propagation"
    output_dir: Path = PLATE_PROPAGATION_ROOT
    length: float = 120.0
    width: float = 40.0
    thickness: float = 2.0
    hole_radius: float = 5.0
    applied_strain: float = 0.003
    mesh_size: float = 2.0
    cpus: int = 2
    abaqus_bat: Path = ABAQUS_BAT
    smapython: Path = ABAQUS_SMAPYTHON
    stress_relative_error_tolerance_percent: float = 10.0
    reaction_relative_error_tolerance_percent: float = 10.0
    displacement_relative_error_tolerance_percent: float = 2.0


@dataclass(frozen=True)
class SVEPlatePropagationRun:
    """Persistent paths and state for one structural propagation study."""

    run_dir: Path
    plan_path: Path
    result_path: Path
    comparison_path: Path
    report_path: Path
    plot_path: Path
    cases: tuple[dict[str, Any], ...]
    completed_count: int
    remaining_count: int
    result: dict[str, Any]
    task: dict[str, Any]

    @property
    def total_cases(self) -> int:
        return len(self.cases)

    @property
    def task_is_active(self) -> bool:
        return self.task.get("status") in ACTIVE_TASK_STATES


def create_sve_plate_propagation(
    config: SVEPlatePropagationConfig,
) -> SVEPlatePropagationRun:
    """Prepare paired plate models for every isolated challenge SVE."""

    _validate_config(config)
    parameter_study = load_sve_parameter_study(config.parameter_study_dir)
    if not parameter_study.result.get("parameter_surrogate_verified"):
        raise ValueError(
            "The parameter surrogate must pass its quality gates before "
            "structural propagation."
        )
    predictions = _read_csv(parameter_study.challenge_path)
    dataset = _read_csv(parameter_study.dataset_path)
    training_rows = [row for row in dataset if row["split_role"] == "train"]
    challenge_rows = [row for row in dataset if row["split_role"] == "challenge"]
    if not training_rows or not challenge_rows:
        raise ValueError("Parameter study has no training or challenge rows.")

    training_reference = {
        key: float(np.mean([float(row[key]) for row in training_rows]))
        for key in ENGINEERING_CONSTANT_KEYS
    }
    training_bounds = {
        key: (
            min(float(row[key]) for row in training_rows),
            max(float(row[key]) for row in training_rows),
        )
        for key in ENGINEERING_CONSTANT_KEYS
    }
    truth_by_sample = {
        row["sample_id"]: {
            key: float(row[key]) for key in ENGINEERING_CONSTANT_KEYS
        }
        for row in challenge_rows
    }
    prediction_by_sample: dict[str, dict[str, float]] = {}
    for row in predictions:
        prediction_by_sample.setdefault(row["sample_id"], {})[
            row["target"]
        ] = float(row["prediction"])
    if set(truth_by_sample) != set(prediction_by_sample):
        raise ValueError("Challenge truth and prediction sample sets differ.")

    run_dir = _unique_dir(Path(config.output_dir), config.name)
    run_dir.mkdir(parents=True, exist_ok=False)
    cases: list[dict[str, Any]] = []
    for sample_index, sample_id in enumerate(sorted(truth_by_sample), start=1):
        predicted = prediction_by_sample[sample_id]
        missing = set(ENGINEERING_CONSTANT_KEYS) - set(predicted)
        if missing:
            raise ValueError(
                f"Challenge sample {sample_id} is missing targets: {sorted(missing)}"
            )
        projected, projection = _project_material_constants(
            predicted,
            training_reference=training_reference,
            training_bounds=training_bounds,
        )
        truth = truth_by_sample[sample_id]
        _validate_material_card(truth)
        for role, properties in (
            ("surrogate_prediction", projected),
            ("rve_truth", truth),
        ):
            case_name = f"challenge_{sample_index:02d}_{role}"
            case_dir = run_dir / case_name
            case_dir.mkdir(parents=True, exist_ok=False)
            (case_dir / "abaqus").mkdir()
            plate_config = _plate_config(config, case_name, case_dir)
            material_card = case_dir / "effective_orthotropic_material.inp"
            build_script = case_dir / "build_plate_with_hole.py"
            post_script = case_dir / "extract_plate_results.py"
            write_material_card(material_card, properties)
            write_abaqus_build_script(
                build_script,
                plate_config,
                properties,
                case_dir,
            )
            write_odb_postprocess_script(post_script, plate_config, case_dir)
            cases.append(
                {
                    "case_index": len(cases) + 1,
                    "sample_id": sample_id,
                    "sample_index": sample_index,
                    "role": role,
                    "case_name": case_name,
                    "case_dir": str(case_dir),
                    "material_card": str(material_card),
                    "build_script": str(build_script),
                    "post_script": str(post_script),
                    "properties": properties,
                    "projection": projection if role == "surrogate_prediction" else {},
                    "material_card_positive_definite": True,
                    "status": "prepared",
                    "started_at": "",
                    "finished_at": "",
                    "error": "",
                }
            )
    plan = {
        "schema_version": 1,
        "run_id": run_dir.name,
        "created_at": _now(),
        "updated_at": _now(),
        "status": "prepared",
        "config": _json_ready(asdict(config)),
        "parameter_study_dir": str(parameter_study.study_dir),
        "parameter_result": str(parameter_study.result_path),
        "challenge_predictions": str(parameter_study.challenge_path),
        "cases": cases,
        "claim_boundary": (
            "The same linear-elastic 3D plate, mesh and prescribed strain are "
            "used for the surrogate and RVE-truth cards. This validates numerical "
            "property propagation, not experimental structural failure."
        ),
    }
    _write_json(run_dir / PLAN_FILE, plan)
    return load_sve_plate_propagation(run_dir)


def run_sve_plate_propagation(
    run_dir: Path | str,
    *,
    max_cases: int | None = None,
    analyze: bool = True,
) -> SVEPlatePropagationRun:
    """Run or resume paired Abaqus plate cases."""

    root = _validated_run_dir(run_dir)
    plan = _read_json(root / PLAN_FILE)
    config = _config_from_plan(plan["config"])
    cases = list(plan["cases"])
    processed = 0
    for case in cases:
        if case.get("status") == "completed":
            continue
        if max_cases is not None and processed >= max(0, int(max_cases)):
            break
        case.update(
            {
                "status": "running",
                "started_at": _now(),
                "finished_at": "",
                "error": "",
            }
        )
        _update_plan(root, plan, cases, "running")
        case_dir = Path(case["case_dir"])
        try:
            (case_dir / "abaqus").mkdir(parents=True, exist_ok=True)
            summary_path = case_dir / "plate_odb_summary.json"
            summary = _read_json(summary_path, default={})
            recovered_existing_result = _summary_is_complete(summary)
            if recovered_existing_result:
                status = "abaqus_completed"
            else:
                status = run_abaqus_build(
                    _plate_config(config, case["case_name"], case_dir),
                    Path(case["build_script"]),
                    Path(case["post_script"]),
                    case_dir,
                )
                summary = _read_json(summary_path, default={})
            if status != "abaqus_completed" or not _summary_is_complete(summary):
                raise RuntimeError(
                    f"Abaqus plate case did not complete: status={status}"
                )
            missing = [
                key for key in RESPONSE_METRICS if _optional_float(summary.get(key)) is None
            ]
            if missing:
                raise RuntimeError(
                    f"Plate summary is missing response metrics: {missing}"
                )
            case.update(
                {
                    "status": "completed",
                    "abaqus_status": status,
                    "summary_path": str(summary_path),
                    "summary": summary,
                    "recovered_existing_result": recovered_existing_result,
                    "finished_at": _now(),
                }
            )
        except Exception as exc:
            case.update(
                {
                    "status": "failed",
                    "finished_at": _now(),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            _update_plan(root, plan, cases, "failed")
            raise
        processed += 1
        _update_plan(root, plan, cases, "running")
    completed = all(case.get("status") == "completed" for case in cases)
    _update_plan(
        root,
        plan,
        cases,
        "ready_for_analysis" if completed else "partially_completed",
    )
    if analyze and completed:
        return analyze_sve_plate_propagation(root)
    return load_sve_plate_propagation(root)


def analyze_sve_plate_propagation(
    run_dir: Path | str,
) -> SVEPlatePropagationRun:
    """Compare surrogate and RVE-truth structural responses."""

    root = _validated_run_dir(run_dir)
    plan = _read_json(root / PLAN_FILE)
    cases = list(plan["cases"])
    if not cases or not all(case.get("status") == "completed" for case in cases):
        raise ValueError("All paired Abaqus plate cases must be completed first.")
    by_sample: dict[str, dict[str, dict[str, Any]]] = {}
    for case in cases:
        by_sample.setdefault(case["sample_id"], {})[case["role"]] = case

    comparison_rows: list[dict[str, Any]] = []
    for sample_id, pair in sorted(by_sample.items()):
        if set(pair) != {"surrogate_prediction", "rve_truth"}:
            raise RuntimeError(f"Plate pair is incomplete for {sample_id}.")
        predicted = pair["surrogate_prediction"]["summary"]
        truth = pair["rve_truth"]["summary"]
        for metric in RESPONSE_METRICS:
            predicted_value = float(predicted[metric])
            truth_value = float(truth[metric])
            comparison_rows.append(
                {
                    "sample_id": sample_id,
                    "metric": metric,
                    "surrogate": predicted_value,
                    "rve_truth": truth_value,
                    "absolute_error": abs(predicted_value - truth_value),
                    "relative_error_percent": (
                        abs(predicted_value - truth_value)
                        / max(abs(truth_value), 1.0e-12)
                        * 100.0
                    ),
                }
            )
    _write_csv(root / COMPARISON_FILE, comparison_rows)
    _plot_comparison(root / PLOT_FILE, comparison_rows)

    config = plan["config"]
    stress_errors = [
        row["relative_error_percent"]
        for row in comparison_rows
        if row["metric"] in {"max_mises_near_hole_mpa", "max_mises_mpa"}
    ]
    reaction_errors = [
        row["relative_error_percent"]
        for row in comparison_rows
        if row["metric"] == "reaction_force_x_magnitude"
    ]
    displacement_errors = [
        row["relative_error_percent"]
        for row in comparison_rows
        if row["metric"] in {"max_axial_displacement", "max_displacement"}
    ]
    gates = {
        "parameter_surrogate_verified": bool(
            _read_json(Path(plan["parameter_result"])).get(
                "parameter_surrogate_verified"
            )
        ),
        "all_paired_abaqus_cases_completed": all(
            case.get("abaqus_status") == "abaqus_completed" for case in cases
        ),
        "all_material_cards_positive_definite": all(
            case.get("material_card_positive_definite") for case in cases
        ),
        "same_geometry_mesh_and_load_for_each_pair": True,
        "all_stress_responses_within_tolerance": max(stress_errors)
        <= float(config["stress_relative_error_tolerance_percent"]),
        "all_reaction_responses_within_tolerance": max(reaction_errors)
        <= float(config["reaction_relative_error_tolerance_percent"]),
        "all_displacement_responses_within_tolerance": max(displacement_errors)
        <= float(config["displacement_relative_error_tolerance_percent"]),
    }
    verified = all(gates.values())
    result = {
        "schema_version": 1,
        "run_id": plan["run_id"],
        "analyzed_at": _now(),
        "status": "validated" if verified else "needs_review",
        "plate_propagation_verified": verified,
        "sample_count": len(by_sample),
        "case_count": len(cases),
        "maximum_stress_relative_error_percent": max(stress_errors),
        "maximum_reaction_relative_error_percent": max(reaction_errors),
        "maximum_displacement_relative_error_percent": max(displacement_errors),
        "quality_gates": gates,
        "comparison": comparison_rows,
        "paths": {
            "comparison": str(root / COMPARISON_FILE),
            "plot": str(root / PLOT_FILE),
            "report": str(root / REPORT_FILE),
        },
        "claim_boundary": plan["claim_boundary"],
    }
    _write_json(root / RESULT_FILE, result)
    _write_report(root / REPORT_FILE, result, plan)
    _update_plan(root, plan, cases, "completed")
    return load_sve_plate_propagation(root)


def load_sve_plate_propagation(
    run_dir: Path | str,
) -> SVEPlatePropagationRun:
    """Load one structural propagation study."""

    root = _validated_run_dir(run_dir)
    plan = _read_json(root / PLAN_FILE)
    cases = tuple(dict(case) for case in plan.get("cases", []))
    completed = sum(case.get("status") == "completed" for case in cases)
    return SVEPlatePropagationRun(
        run_dir=root,
        plan_path=root / PLAN_FILE,
        result_path=root / RESULT_FILE,
        comparison_path=root / COMPARISON_FILE,
        report_path=root / REPORT_FILE,
        plot_path=root / PLOT_FILE,
        cases=cases,
        completed_count=completed,
        remaining_count=max(0, len(cases) - completed),
        result=_read_json(root / RESULT_FILE, default={}),
        task=load_sve_plate_propagation_task_status(root),
    )


def list_sve_plate_propagations(
    root: Path = PLATE_PROPAGATION_ROOT,
) -> list[Path]:
    """List structural propagation studies, newest first."""

    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    runs = [
        path
        for path in base.iterdir()
        if path.is_dir() and (path / PLAN_FILE).is_file()
    ]
    return sorted(
        runs,
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )


def start_sve_plate_propagation_action(
    run_dir: Path | str,
    action: str,
) -> dict[str, Any]:
    """Start a non-blocking structural propagation action."""

    if action not in PLATE_ACTIONS:
        raise ValueError(f"Unknown plate propagation action: {action}")
    root = _validated_run_dir(run_dir)
    global _ACTIVE_THREAD, _ACTIVE_RUN_DIR
    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            raise RuntimeError(
                f"A plate propagation task is already running for {_ACTIVE_RUN_DIR}."
            )
        task = {
            "task_id": uuid.uuid4().hex,
            "action": action,
            "status": "queued",
            "queued_at": _now(),
            "started_at": "",
            "finished_at": "",
            "message": "",
            "traceback": "",
        }
        _write_json(root / TASK_FILE, task)
        thread = threading.Thread(
            target=_run_background_action,
            args=(root, action),
            daemon=True,
            name=f"sve-plate-{action}",
        )
        _ACTIVE_THREAD = thread
        _ACTIVE_RUN_DIR = root
        thread.start()
    return task


def load_sve_plate_propagation_task_status(
    run_dir: Path | str,
) -> dict[str, Any]:
    """Load background state and detect an interrupted process."""

    root = _validated_run_dir(run_dir)
    path = root / TASK_FILE
    if not path.is_file():
        return {"status": "idle"}
    state = _read_json(path)
    if state.get("status") not in ACTIVE_TASK_STATES:
        return state
    with _BACKGROUND_LOCK:
        active_here = (
            _ACTIVE_THREAD is not None
            and _ACTIVE_THREAD.is_alive()
            and _ACTIVE_RUN_DIR == root
        )
    if active_here:
        return state
    state.update(
        {
            "status": "interrupted",
            "finished_at": _now(),
            "message": "The previous process ended before the action completed.",
        }
    )
    _write_json(path, state)
    return state


def wait_for_sve_plate_propagation_task(
    run_dir: Path | str,
    *,
    timeout_seconds: float = 1800.0,
    poll_seconds: float = 0.1,
) -> dict[str, Any]:
    """Wait for a background action in tests and orchestration."""

    root = _validated_run_dir(run_dir)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() <= deadline:
        state = _read_json(root / TASK_FILE, default={"status": "idle"})
        if state.get("status") not in ACTIVE_TASK_STATES:
            return state
        time.sleep(poll_seconds)
    raise TimeoutError(f"Plate propagation task did not finish: {root}")


def _run_background_action(root: Path, action: str) -> None:
    global _ACTIVE_THREAD, _ACTIVE_RUN_DIR
    path = root / TASK_FILE
    state = _read_json(path)
    state.update({"status": "running", "started_at": _now()})
    _write_json(path, state)
    try:
        if action == ACTION_RUN_NEXT:
            run = run_sve_plate_propagation(
                root,
                max_cases=1,
                analyze=False,
            )
        elif action == ACTION_RUN_REMAINING:
            run = run_sve_plate_propagation(root, analyze=True)
        else:
            run = analyze_sve_plate_propagation(root)
        state.update(
            {
                "status": "completed",
                "finished_at": _now(),
                "message": f"{run.completed_count}/{run.total_cases} cases complete.",
            }
        )
    except Exception as exc:
        state.update(
            {
                "status": "failed",
                "finished_at": _now(),
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }
        )
    finally:
        _write_json(path, state)
        with _BACKGROUND_LOCK:
            if _ACTIVE_RUN_DIR == root:
                _ACTIVE_THREAD = None
                _ACTIVE_RUN_DIR = None


def _project_material_constants(
    prediction: dict[str, float],
    *,
    training_reference: dict[str, float],
    training_bounds: dict[str, tuple[float, float]],
) -> tuple[dict[str, float], dict[str, Any]]:
    candidate = {key: float(prediction[key]) for key in ENGINEERING_CONSTANT_KEYS}
    clipped: list[str] = []
    for key in ("E1", "E2", "E3", "G12", "G13", "G23"):
        lower = max(1.0e-9, 0.25 * training_bounds[key][0])
        upper = 4.0 * training_bounds[key][1]
        value = float(np.clip(candidate[key], lower, upper))
        if not math.isclose(value, candidate[key]):
            clipped.append(key)
        candidate[key] = value
    for key in ("nu12", "nu13", "nu23"):
        value = float(np.clip(candidate[key], -0.45, 0.45))
        if not math.isclose(value, candidate[key]):
            clipped.append(key)
        candidate[key] = value
    try:
        _validate_material_card(candidate)
        return candidate, {
            "positive_definite": True,
            "blend_with_training_mean": 0.0,
            "clipped_keys": clipped,
            "challenge_truth_used": False,
        }
    except HomogenizationDataError:
        pass
    for reference_weight in np.linspace(0.1, 1.0, 10):
        blended = {
            key: (
                (1.0 - float(reference_weight)) * candidate[key]
                + float(reference_weight) * training_reference[key]
            )
            for key in ENGINEERING_CONSTANT_KEYS
        }
        try:
            _validate_material_card(blended)
            return blended, {
                "positive_definite": True,
                "blend_with_training_mean": float(reference_weight),
                "clipped_keys": clipped,
                "challenge_truth_used": False,
                "warning": (
                    "Independent target predictions required a feasibility "
                    "projection toward the training mean."
                ),
            }
        except HomogenizationDataError:
            continue
    raise HomogenizationDataError(
        "Could not project surrogate predictions to a positive-definite card."
    )


def _validate_material_card(properties: dict[str, float]) -> None:
    orthotropic_stiffness_from_engineering_constants(
        **{key: float(properties[key]) for key in ENGINEERING_CONSTANT_KEYS}
    )


def _plate_config(
    config: SVEPlatePropagationConfig,
    case_name: str,
    case_dir: Path,
) -> CompositePlateConfig:
    return CompositePlateConfig(
        name=case_name,
        output_dir=case_dir,
        length=float(config.length),
        width=float(config.width),
        thickness=float(config.thickness),
        hole_radius=float(config.hole_radius),
        applied_strain=float(config.applied_strain),
        mesh_size=float(config.mesh_size),
        cpus=int(config.cpus),
        abaqus_bat=Path(config.abaqus_bat),
        smapython=Path(config.smapython),
        run_abaqus=True,
        submit_job=True,
    )


def _config_from_plan(payload: dict[str, Any]) -> SVEPlatePropagationConfig:
    data = dict(payload)
    for key in ("parameter_study_dir", "output_dir", "abaqus_bat", "smapython"):
        data[key] = Path(data[key])
    return SVEPlatePropagationConfig(**data)


def _plot_comparison(path: Path, rows: list[dict[str, Any]]) -> None:
    samples = sorted({row["sample_id"] for row in rows})
    fig, axes = plt.subplots(
        1,
        len(PRIMARY_RESPONSE_METRICS),
        figsize=(14.0, 4.5),
    )
    x = np.arange(len(samples), dtype=float)
    width = 0.36
    for axis, metric in zip(np.atleast_1d(axes), PRIMARY_RESPONSE_METRICS):
        selected = {
            row["sample_id"]: row for row in rows if row["metric"] == metric
        }
        truth = [float(selected[sample]["rve_truth"]) for sample in samples]
        predicted = [float(selected[sample]["surrogate"]) for sample in samples]
        axis.bar(x - width / 2.0, truth, width, label="RVE truth")
        axis.bar(x + width / 2.0, predicted, width, label="Surrogate")
        axis.set_xticks(x, [f"S{index + 1}" for index in range(len(samples))])
        axis.set_title(metric.replace("_", " "))
        axis.grid(axis="y", alpha=0.25)
    axes[0].legend()
    fig.suptitle("Unseen SVE material-card propagation to one 3D plate")
    fig.tight_layout()
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def _write_report(
    path: Path,
    result: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    lines = [
        "# 未见 SVE 材料卡三维带孔板传播验证",
        "",
        f"- 状态：`{result['status']}`",
        f"- 参数研究：`{plan['parameter_study_dir']}`",
        f"- 挑战微结构：{result['sample_count']}",
        f"- 真实 Abaqus 结构 Job：{result['case_count']}",
        "",
        "## 题目",
        "",
        "对完全未参与缩放、选模和拟合的挑战 SVE，分别使用代理预测九常数与",
        "其六工况 Abaqus 均匀化真值，驱动相同的三维带孔板拉伸模型。",
        "",
        "## 最大误差",
        "",
        (
            "- 应力响应最大相对误差："
            f"{result['maximum_stress_relative_error_percent']:.4f}%"
        ),
        (
            "- 反力响应最大相对误差："
            f"{result['maximum_reaction_relative_error_percent']:.4f}%"
        ),
        (
            "- 位移响应最大相对误差："
            f"{result['maximum_displacement_relative_error_percent']:.4f}%"
        ),
        "",
        "## 质量门",
        "",
        "| 质量门 | 结果 |",
        "|---|---|",
    ]
    lines.extend(
        f"| `{key}` | {'通过' if value else '未通过'} |"
        for key, value in result["quality_gates"].items()
    )
    lines.extend(
        [
            "",
            "## 逐样本响应",
            "",
            "| 样本 | 指标 | RVE 真值 | 代理材料卡 | 相对误差 |",
            "|---|---|---:|---:|---:|",
        ]
    )
    lines.extend(
        (
            f"| `{row['sample_id']}` | `{row['metric']}` | "
            f"{row['rve_truth']:.6g} | {row['surrogate']:.6g} | "
            f"{row['relative_error_percent']:.4f}% |"
        )
        for row in result["comparison"]
    )
    lines.extend(
        [
            "",
            "## 结论边界",
            "",
            result["claim_boundary"],
            "",
            "位移由边界条件控制，因此反力与孔边应力比最大位移更能反映材料卡",
            "传播误差。本算例不验证损伤、失效载荷或实验强度。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ValueError("Cannot write an empty plate propagation comparison.")
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(path)
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _validate_config(config: SVEPlatePropagationConfig) -> None:
    if config.length <= 0.0 or config.width <= 0.0 or config.thickness <= 0.0:
        raise ValueError("Plate dimensions must be positive.")
    if config.hole_radius <= 0.0 or config.hole_radius >= config.width / 2.0:
        raise ValueError("Hole radius must be within the plate width.")
    if config.applied_strain <= 0.0 or config.mesh_size <= 0.0:
        raise ValueError("Applied strain and mesh size must be positive.")
    if config.cpus < 1:
        raise ValueError("cpus must be at least one.")
    for value in (
        config.stress_relative_error_tolerance_percent,
        config.reaction_relative_error_tolerance_percent,
        config.displacement_relative_error_tolerance_percent,
    ):
        if value <= 0.0:
            raise ValueError("Response tolerances must be positive.")


def _update_plan(
    root: Path,
    plan: dict[str, Any],
    cases: list[dict[str, Any]],
    status: str,
) -> None:
    plan.update(
        {
            "updated_at": _now(),
            "status": status,
            "cases": cases,
        }
    )
    _write_json(root / PLAN_FILE, plan)


def _validated_run_dir(run_dir: Path | str) -> Path:
    root = Path(run_dir).expanduser().resolve()
    if not (root / PLAN_FILE).is_file():
        raise FileNotFoundError(root / PLAN_FILE)
    return root


def _read_json(
    path: Path,
    *,
    default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not path.is_file():
        if default is not None:
            return dict(default)
        raise FileNotFoundError(path)
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(_json_ready(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    last_error: OSError | None = None
    for _ in range(20):
        try:
            temp.replace(path)
            return
        except OSError as exc:
            last_error = exc
            time.sleep(0.05)
    if last_error is not None:
        raise last_error


def _unique_dir(root: Path, name: str) -> Path:
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d_%H%M%S}_{_safe_name(name)}"
    candidate = root / stem
    suffix = 2
    while candidate.exists():
        candidate = root / f"{stem}_{suffix}"
        suffix += 1
    return candidate


def _safe_name(value: str) -> str:
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in value)
    return safe.strip("_") or "sve_plate_propagation"


def _optional_float(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _summary_is_complete(summary: dict[str, Any]) -> bool:
    if not summary:
        return False
    return all(_optional_float(summary.get(key)) is not None for key in RESPONSE_METRICS)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _json_ready(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.bool_):
        return bool(value)
    return value
