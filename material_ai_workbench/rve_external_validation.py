"""External literature validation for periodic RVE homogenization."""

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
from importlib.resources import files
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg", force=True)

import matplotlib.pyplot as plt

from material_ai_workbench.config import WORKSPACE_ROOT
from material_ai_workbench.periodic_sve import PeriodicSVEConfig, generate_periodic_sve
from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    apply_external_validation_evidence,
    load_periodic_sve_abaqus_run,
    prepare_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
)

EXTERNAL_VALIDATION_ROOT = WORKSPACE_ROOT / "external_validations"
BENCHMARK_RESOURCE = "rve_benchmarks.json"
PLAN_FILE = "rve_external_validation_plan.json"
RESULT_FILE = "rve_external_validation_result.json"
COMPARISON_FILE = "rve_external_validation_comparison.csv"
REPORT_FILE = "rve_external_validation_report_cn.md"
PLOT_FILE = "rve_external_validation_comparison.png"
TASK_FILE = "rve_external_validation_task.json"
ACTIVE_TASK_STATES = {"queued", "running"}

_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_STUDY_DIR: Path | None = None


@dataclass
class RVEExternalValidationConfig:
    """Configuration for one published periodic-RVE benchmark."""

    benchmark_id: str = "ye_wang_2017_boron_aluminum_square_vf047"
    name: str = "ye_wang_external_validation"
    output_dir: Path = EXTERNAL_VALIDATION_ROOT
    transverse_elements: int = 64
    extrusion_elements: int = 2
    raster_size: int = 256
    random_seed: int = 16
    cpus: int = 2
    modulus_relative_error_tolerance_percent: float = 5.0
    poisson_absolute_error_tolerance: float = 0.03
    volume_fraction_absolute_tolerance: float = 0.015


@dataclass(frozen=True)
class RVEExternalValidationStudy:
    """Persistent paths and current result for one benchmark study."""

    study_dir: Path
    plan_path: Path
    result_path: Path
    comparison_path: Path
    report_path: Path
    plot_path: Path
    sve_dir: Path
    run_dir: Path
    result: dict[str, Any]
    task: dict[str, Any]

    @property
    def task_is_active(self) -> bool:
        return self.task.get("status") in ACTIVE_TASK_STATES


def load_rve_benchmarks() -> dict[str, dict[str, Any]]:
    """Load packaged, source-attributed RVE benchmark definitions."""

    resource = files("material_ai_workbench.resources").joinpath(BENCHMARK_RESOURCE)
    payload = json.loads(resource.read_text(encoding="utf-8"))
    return {
        str(row["benchmark_id"]): dict(row)
        for row in payload.get("benchmarks", [])
    }


def create_rve_external_validation(
    config: RVEExternalValidationConfig | None = None,
) -> RVEExternalValidationStudy:
    """Generate and prepare the published square-packing benchmark."""

    cfg = config or RVEExternalValidationConfig()
    _validate_config(cfg)
    benchmark = _benchmark(cfg.benchmark_id)
    geometry = benchmark["geometry"]
    constituents = benchmark["constituents_mpa"]
    study_dir = _unique_dir(Path(cfg.output_dir), cfg.name)
    sves_root = study_dir / "sves"
    runs_root = study_dir / "runs"
    sves_root.mkdir(parents=True, exist_ok=False)
    runs_root.mkdir(parents=True, exist_ok=False)

    generated = generate_periodic_sve(
        PeriodicSVEConfig(
            name="square_packing_vf047",
            output_dir=sves_root,
            target_vf=float(geometry["fiber_volume_fraction"]),
            fiber_count=1,
            cell_size=1.0,
            minimum_gap=0.0,
            raster_size=cfg.raster_size,
            random_seed=cfg.random_seed,
        )
    )
    prepared = prepare_periodic_sve_abaqus(
        PeriodicSVEAbaqusConfig(
            source_sve_dir=generated.run_dir,
            name="published_benchmark",
            output_dir=runs_root,
            transverse_elements=cfg.transverse_elements,
            extrusion_elements=cfg.extrusion_elements,
            macro_strain=float(benchmark["source_protocol"]["macro_strain"]),
            fiber_e=float(constituents["fiber_e"]),
            fiber_nu=float(constituents["fiber_nu"]),
            matrix_e=float(constituents["matrix_e"]),
            matrix_nu=float(constituents["matrix_nu"]),
            cpus=cfg.cpus,
        )
    )
    plan = {
        "schema_version": 1,
        "study_id": study_dir.name,
        "created_at": _now(),
        "status": "prepared",
        "config": _json_ready(asdict(cfg)),
        "benchmark": benchmark,
        "sve_dir": str(generated.run_dir),
        "run_dir": str(prepared.run_dir),
        "axis_mapping": {
            "source_fiber_axis_3": "workbench_fiber_axis_1",
            "source_transverse_axes_1_2": "workbench_transverse_axes_2_3",
        },
        "claim_boundary": benchmark["claim_boundary"],
    }
    _write_json(study_dir / PLAN_FILE, plan)
    return load_rve_external_validation(study_dir)


def run_rve_external_validation(
    study_dir: Path | str,
) -> RVEExternalValidationStudy:
    """Solve the benchmark, compare reported values and write evidence."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    benchmark = plan["benchmark"]
    run = solve_periodic_sve_abaqus(plan["run_dir"])
    if not run.summary.get("abaqus_labels_available"):
        raise RuntimeError("The benchmark did not produce valid Abaqus labels.")
    result = _compare_benchmark(run.summary, benchmark, plan.get("config", {}))
    result.update(
        {
            "schema_version": 1,
            "study_id": plan["study_id"],
            "benchmark_id": benchmark["benchmark_id"],
            "analyzed_at": _now(),
            "run_dir": str(run.run_dir),
            "sve_dir": plan["sve_dir"],
            "source": {
                "title": benchmark["title"],
                "authors": benchmark["authors"],
                "year": benchmark["year"],
                "arxiv_id": benchmark.get("arxiv_id"),
                "url": benchmark["url"],
                "pdf_url": benchmark["pdf_url"],
                "evidence_location": benchmark["evidence_location"],
            },
            "claim_boundary": benchmark["claim_boundary"],
        }
    )
    _write_json(root / RESULT_FILE, result)
    _write_comparison_csv(root / COMPARISON_FILE, result["comparisons"])
    _plot_comparison(root / PLOT_FILE, result["comparisons"])
    _write_report(root, result=result, benchmark=benchmark)
    promoted = apply_external_validation_evidence(
        run.run_dir,
        evidence_path=root / RESULT_FILE,
        verified=bool(result["external_validation_verified"]),
        benchmark_id=str(benchmark["benchmark_id"]),
        scope="sample_specific",
    )
    result["benchmark_run_quality_gates"] = promoted.summary.get("quality_gates", {})
    _write_json(root / RESULT_FILE, result)
    plan.update(
        {
            "updated_at": _now(),
            "status": (
                "validated"
                if result["external_validation_verified"]
                else "not_validated"
            ),
        }
    )
    _write_json(root / PLAN_FILE, plan)
    return load_rve_external_validation(root)


def promote_external_validation_to_statistical_study(
    external_study_dir: Path | str,
    statistical_study_dir: Path | str,
) -> dict[str, Any]:
    """Apply passed solver-protocol evidence to every statistical label."""

    external = load_rve_external_validation(external_study_dir)
    if not external.result.get("external_validation_verified"):
        raise ValueError("External validation must pass before it can be promoted.")
    evidence_path = external.result_path
    benchmark_id = str(external.result["benchmark_id"])

    from material_ai_workbench.periodic_sve_statistics import (
        analyze_sve_statistics,
        load_sve_statistical_study,
    )

    statistical = load_sve_statistical_study(statistical_study_dir)
    promoted: list[str] = []
    for sample in statistical.samples:
        run = apply_external_validation_evidence(
            sample["run_dir"],
            evidence_path=evidence_path,
            verified=True,
            benchmark_id=benchmark_id,
            scope="solver_protocol",
        )
        promoted.append(str(run.run_dir))
    refreshed = analyze_sve_statistics(statistical.study_dir)
    production_count = sum(
        bool(
            load_periodic_sve_abaqus_run(sample["run_dir"])
            .summary.get("quality_gates", {})
            .get("production_training_label_ready")
        )
        for sample in refreshed.samples
    )
    payload = {
        "external_study_dir": str(external.study_dir),
        "statistical_study_dir": str(refreshed.study_dir),
        "benchmark_id": benchmark_id,
        "promoted_label_count": len(promoted),
        "production_training_label_count": production_count,
        "training_dataset": str(refreshed.dataset_path),
        "promoted_runs": promoted,
    }
    _write_json(external.study_dir / "statistical_promotion.json", payload)
    return payload


def list_rve_external_validations(
    root: Path = EXTERNAL_VALIDATION_ROOT,
) -> list[Path]:
    """List external validation studies, newest first."""

    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    studies = [
        path
        for path in base.iterdir()
        if path.is_dir() and (path / PLAN_FILE).is_file()
    ]
    return sorted(
        studies,
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )


def load_rve_external_validation_task_status(
    study_dir: Path | str,
) -> dict[str, Any]:
    """Load background state and detect an interrupted process."""

    root = _validated_study_dir(study_dir)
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
            and _ACTIVE_STUDY_DIR == root
        )
    if active_here:
        return state
    state.update(
        {
            "status": "interrupted",
            "finished_at": _now(),
            "message": "The previous process ended before validation completed.",
        }
    )
    _write_json(path, state)
    return state


def start_rve_external_validation(
    study_dir: Path | str,
) -> dict[str, Any]:
    """Start the six-job literature benchmark without blocking the UI."""

    root = _validated_study_dir(study_dir)
    global _ACTIVE_THREAD, _ACTIVE_STUDY_DIR
    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            raise RuntimeError(
                f"An external-validation task is already running for "
                f"{_ACTIVE_STUDY_DIR}."
            )
        task = {
            "task_id": uuid.uuid4().hex,
            "action": "run_external_validation",
            "status": "queued",
            "queued_at": _now(),
            "started_at": "",
            "finished_at": "",
            "message": "",
            "traceback": "",
        }
        _write_json(root / TASK_FILE, task)
        thread = threading.Thread(
            target=_run_background_validation,
            args=(root, task["task_id"]),
            daemon=True,
            name="rve-external-validation",
        )
        _ACTIVE_THREAD = thread
        _ACTIVE_STUDY_DIR = root
        thread.start()
    return task


def wait_for_rve_external_validation(
    study_dir: Path | str,
    *,
    timeout_seconds: float = 900.0,
    poll_seconds: float = 0.1,
) -> dict[str, Any]:
    """Wait for the background benchmark in tests and orchestration."""

    root = _validated_study_dir(study_dir)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() <= deadline:
        state = _read_json(root / TASK_FILE, default={"status": "idle"})
        if state.get("status") not in ACTIVE_TASK_STATES:
            return state
        time.sleep(poll_seconds)
    raise TimeoutError(f"External validation did not finish: {root}")


def _run_background_validation(root: Path, task_id: str) -> None:
    global _ACTIVE_THREAD, _ACTIVE_STUDY_DIR
    path = root / TASK_FILE
    state = _read_json(path)
    state.update({"status": "running", "started_at": _now()})
    _write_json(path, state)
    try:
        study = run_rve_external_validation(root)
        state.update(
            {
                "status": "completed",
                "finished_at": _now(),
                "message": str(study.result.get("status", "completed")),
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
            if _ACTIVE_STUDY_DIR == root:
                _ACTIVE_THREAD = None
                _ACTIVE_STUDY_DIR = None


def load_rve_external_validation(
    study_dir: Path | str,
) -> RVEExternalValidationStudy:
    """Load one external-validation study from disk."""

    root = _validated_study_dir(study_dir)
    plan = _read_json(root / PLAN_FILE)
    return RVEExternalValidationStudy(
        study_dir=root,
        plan_path=root / PLAN_FILE,
        result_path=root / RESULT_FILE,
        comparison_path=root / COMPARISON_FILE,
        report_path=root / REPORT_FILE,
        plot_path=root / PLOT_FILE,
        sve_dir=Path(plan["sve_dir"]),
        run_dir=Path(plan["run_dir"]),
        result=_read_json(root / RESULT_FILE, default={}),
        task=load_rve_external_validation_task_status(root),
    )


def _compare_benchmark(
    summary: dict[str, Any],
    benchmark: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    props = summary["homogenized_properties"]
    reported = benchmark["reported_effective_properties"]
    actual = {
        "fiber_axis_youngs_modulus_mpa": float(props["E1"]),
        "transverse_youngs_modulus_mpa": (
            float(props["E2"]) + float(props["E3"])
        )
        / 2.0,
        "longitudinal_shear_modulus_mpa": (
            float(props["G12"]) + float(props["G13"])
        )
        / 2.0,
        "transverse_shear_modulus_mpa": float(props["G23"]),
        "fiber_loading_poisson_ratio": (
            float(props["nu12"]) + float(props["nu13"])
        )
        / 2.0,
        "transverse_plane_poisson_ratio": float(props["nu23"]),
    }
    modulus_tolerance = float(
        config.get("modulus_relative_error_tolerance_percent", 5.0)
    )
    poisson_tolerance = float(
        config.get("poisson_absolute_error_tolerance", 0.03)
    )
    comparisons: list[dict[str, Any]] = []
    for quantity, predicted in actual.items():
        reference = float(reported[quantity])
        is_poisson = "poisson" in quantity
        absolute_error = abs(predicted - reference)
        relative_error_percent = (
            absolute_error / abs(reference) * 100.0
            if abs(reference) > 1.0e-12
            else math.inf
        )
        tolerance = poisson_tolerance if is_poisson else modulus_tolerance
        passed = (
            absolute_error <= tolerance
            if is_poisson
            else relative_error_percent <= tolerance
        )
        comparisons.append(
            {
                "quantity": quantity,
                "kind": "poisson_ratio" if is_poisson else "modulus_mpa",
                "reference": reference,
                "predicted": predicted,
                "absolute_error": absolute_error,
                "relative_error_percent": relative_error_percent,
                "tolerance": tolerance,
                "tolerance_kind": (
                    "absolute_error" if is_poisson else "relative_error_percent"
                ),
                "passed": passed,
            }
        )
    phase = summary.get("phase_quality", {})
    vf_error = abs(
        float(phase.get("solver_raster_vf", math.nan))
        - float(benchmark["geometry"]["fiber_volume_fraction"])
    )
    gates = {
        "six_quality_gated_abaqus_labels_available": bool(
            summary.get("abaqus_labels_available")
        ),
        "benchmark_volume_fraction_reproduced": vf_error
        <= float(config.get("volume_fraction_absolute_tolerance", 0.015)),
        "all_reported_moduli_within_tolerance": all(
            row["passed"] for row in comparisons if row["kind"] == "modulus_mpa"
        ),
        "all_reported_poisson_ratios_within_tolerance": all(
            row["passed"]
            for row in comparisons
            if row["kind"] == "poisson_ratio"
        ),
    }
    verified = all(gates.values())
    return {
        "status": "validated" if verified else "not_validated",
        "external_validation_verified": verified,
        "solver_raster_vf": phase.get("solver_raster_vf"),
        "reference_vf": benchmark["geometry"]["fiber_volume_fraction"],
        "volume_fraction_absolute_error": vf_error,
        "tolerances": {
            "modulus_relative_error_percent": float(
                config.get("modulus_relative_error_tolerance_percent", 5.0)
            ),
            "poisson_absolute_error": float(
                config.get("poisson_absolute_error_tolerance", 0.03)
            ),
            "volume_fraction_absolute_error": float(
                config.get("volume_fraction_absolute_tolerance", 0.015)
            ),
        },
        "comparisons": comparisons,
        "quality_gates": gates,
    }


def _write_comparison_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _plot_comparison(path: Path, rows: list[dict[str, Any]]) -> None:
    modulus = [row for row in rows if row["kind"] == "modulus_mpa"]
    poisson = [row for row in rows if row["kind"] == "poisson_ratio"]
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    for axis, selected, title, ylabel in (
        (axes[0], modulus, "Published modulus benchmark", "MPa"),
        (axes[1], poisson, "Published Poisson-ratio benchmark", "Ratio"),
    ):
        x = list(range(len(selected)))
        width = 0.36
        axis.bar(
            [value - width / 2 for value in x],
            [row["reference"] for row in selected],
            width,
            label="Published",
            color="#26734d",
        )
        axis.bar(
            [value + width / 2 for value in x],
            [row["predicted"] for row in selected],
            width,
            label="Workbench Abaqus",
            color="#315b9a",
        )
        axis.set_xticks(x)
        axis.set_xticklabels(
            [_short_quantity(row["quantity"]) for row in selected]
        )
        axis.set_title(title)
        axis.set_ylabel(ylabel)
        axis.grid(axis="y", alpha=0.25)
        axis.legend()
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def _write_report(
    root: Path,
    *,
    result: dict[str, Any],
    benchmark: dict[str, Any],
) -> None:
    rows = "\n".join(
        "| {quantity} | {reference:.6g} | {predicted:.6g} | "
        "{relative_error_percent:.3f}% | {passed} |".format(**row)
        for row in result["comparisons"]
    )
    gates = result["quality_gates"]
    body = f"""# RVE 外部文献验证报告

## 结论

- 状态：`{result["status"]}`
- 外部验证通过：`{result["external_validation_verified"]}`
- 基准：`{benchmark["benchmark_id"]}`
- Abaqus 求解目录：`{result["run_dir"]}`

## 文献来源

Fan Ye and Hu Wang, *{benchmark["title"]}*, 2017,
arXiv:`{benchmark.get("arxiv_id")}`。

- 原文：{benchmark["url"]}
- 数值位置：{benchmark["evidence_location"]}
- 体系：单向连续圆纤维、方形周期排列、`Vf=0.47`
- 纤维：`E=379300 MPa, nu=0.1`
- 基体：`E=68300 MPa, nu=0.3`

## 数值对照

| 量 | 文献值 | 本项目 Abaqus | 相对误差 | 通过 |
|---|---:|---:|---:|---|
{rows}

泊松比的门限按绝对误差判断，表中的相对误差仅用于辅助阅读。

## 质量门

- 六工况标签有效：`{gates["six_quality_gated_abaqus_labels_available"]}`
- 体积分数复现：`{gates["benchmark_volume_fraction_reproduced"]}`
- 全部模量在误差门内：`{gates["all_reported_moduli_within_tolerance"]}`
- 全部泊松比在误差门内：`{gates["all_reported_poisson_ratios_within_tolerance"]}`

## 证据范围

{benchmark["claim_boundary"]}

该证据验证相同两相圆纤维体系下的周期边界、六工况求解和 ODB
均匀化算法。它不是对碳纤维/环氧具体牌号、界面损伤或强度失效的实验标定。
"""
    (root / REPORT_FILE).write_text(body, encoding="utf-8")


def _benchmark(benchmark_id: str) -> dict[str, Any]:
    benchmarks = load_rve_benchmarks()
    try:
        return benchmarks[str(benchmark_id)]
    except KeyError as exc:
        raise ValueError(f"Unknown RVE benchmark: {benchmark_id}") from exc


def _validated_study_dir(study_dir: Path | str) -> Path:
    root = Path(study_dir).expanduser().resolve()
    if not (root / PLAN_FILE).is_file():
        raise FileNotFoundError(f"External-validation plan not found: {root}")
    return root


def _validate_config(config: RVEExternalValidationConfig) -> None:
    _benchmark(config.benchmark_id)
    if config.transverse_elements < 16:
        raise ValueError("transverse_elements must be at least 16.")
    if config.extrusion_elements < 1:
        raise ValueError("extrusion_elements must be positive.")
    if config.raster_size < config.transverse_elements:
        raise ValueError("raster_size must not be smaller than the solver mesh.")
    if config.cpus < 1:
        raise ValueError("cpus must be positive.")
    if config.modulus_relative_error_tolerance_percent <= 0.0:
        raise ValueError("modulus tolerance must be positive.")
    if config.poisson_absolute_error_tolerance <= 0.0:
        raise ValueError("Poisson tolerance must be positive.")


def _read_json(
    path: Path,
    *,
    default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not path.is_file():
        if default is not None:
            return default
        raise FileNotFoundError(path)
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(_json_ready(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    for attempt in range(20):
        try:
            temporary.replace(path)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.025)


def _unique_dir(root: Path, name: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = root / f"{prefix}_{_safe_name(name)}"
    candidate = base
    index = 2
    while candidate.exists():
        candidate = root / f"{base.name}_{index}"
        index += 1
    return candidate


def _short_quantity(quantity: str) -> str:
    return {
        "fiber_axis_youngs_modulus_mpa": "E_fiber",
        "transverse_youngs_modulus_mpa": "E_trans",
        "longitudinal_shear_modulus_mpa": "G_long",
        "transverse_shear_modulus_mpa": "G_trans",
        "fiber_loading_poisson_ratio": "nu_fiber",
        "transverse_plane_poisson_ratio": "nu_trans",
    }[quantity]


def _safe_name(value: str) -> str:
    return "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(value).strip()
    ).strip("_") or "external_validation"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _json_ready(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    return value
