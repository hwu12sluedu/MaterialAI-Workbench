"""Product-facing orchestration for long-running RVE pilot studies.

The scientific workflow lives in :mod:`material_ai_workbench.rve_pilot`.
This module adds persistent summaries, guarded background execution and
evidence export for desktop and Streamlit clients.
"""

from __future__ import annotations

import io
import json
import threading
import time
import traceback
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from material_ai_workbench.config import WORKSPACE_ROOT
from material_ai_workbench.rve_pilot import (
    RVEPilotConfig,
    analyze_rve_elastic_pilot,
    build_rve_pilot_dataset,
    create_rve_elastic_pilot_plan,
    rerun_rve_pilot_plate_validation,
    run_rve_elastic_pilot_plan,
)

RVE_STUDIES_ROOT = WORKSPACE_ROOT / "rve_pilots"
ACTION_STATUS_FILE = "workbench_task.json"

ACTION_RUN_NEXT = "run_next_sample"
ACTION_RUN_REMAINING = "run_remaining_samples"
ACTION_ANALYZE = "analyze_models"
ACTION_VALIDATE_PLATE = "validate_plate"
RVE_STUDY_ACTIONS = (
    ACTION_RUN_NEXT,
    ACTION_RUN_REMAINING,
    ACTION_ANALYZE,
    ACTION_VALIDATE_PLATE,
)
ACTIVE_ACTION_STATES = {"queued", "running"}
TERMINAL_ACTION_STATES = {"completed", "failed", "interrupted"}

_ACTION_LABELS = {
    ACTION_RUN_NEXT: "运行下一个 RVE 样本",
    ACTION_RUN_REMAINING: "运行全部剩余 RVE 样本",
    ACTION_ANALYZE: "训练并评估代理模型",
    ACTION_VALIDATE_PLATE: "运行带孔板传播验证",
}
_BACKGROUND_LOCK = threading.Lock()
_ACTIVE_THREAD: threading.Thread | None = None
_ACTIVE_RUN_DIR: Path | None = None


@dataclass(frozen=True)
class RVEStudySnapshot:
    """Read-only product summary assembled from one pilot directory."""

    run_dir: Path
    name: str
    created_at: str
    updated_at: str
    samples: tuple[dict[str, Any], ...]
    status_counts: dict[str, int]
    accepted_count: int
    accepted_training_count: int
    accepted_external_count: int
    completed_count: int
    remaining_count: int
    metrics: dict[str, Any]
    unseen_prediction: dict[str, Any]
    plate_validation: dict[str, Any]
    action: dict[str, Any]

    @property
    def total_samples(self) -> int:
        return len(self.samples)

    @property
    def progress_fraction(self) -> float:
        if not self.total_samples:
            return 0.0
        return self.completed_count / self.total_samples

    @property
    def action_is_active(self) -> bool:
        return self.action.get("status") in ACTIVE_ACTION_STATES

    @property
    def can_analyze(self) -> bool:
        return self.accepted_training_count >= 4

    @property
    def can_validate_plate(self) -> bool:
        return self.unseen_prediction.get("status") == "predicted"


def create_rve_study(
    config: RVEPilotConfig | None = None,
) -> RVEStudySnapshot:
    """Create a resumable study without starting Abaqus."""

    created = create_rve_elastic_pilot_plan(config or RVEPilotConfig())
    return load_rve_study(created.run_dir)


def list_rve_studies(root: Path | str = RVE_STUDIES_ROOT) -> list[Path]:
    """List valid pilot directories newest first."""

    base = Path(root).expanduser()
    if not base.exists():
        return []
    studies = [
        path
        for path in base.iterdir()
        if path.is_dir() and (path / "pilot_plan.json").is_file()
    ]
    return sorted(
        studies,
        key=lambda path: (path.stat().st_mtime, path.name),
        reverse=True,
    )


def load_rve_study(plan_dir: Path | str) -> RVEStudySnapshot:
    """Load a robust desktop summary while a background run may be writing."""

    root = _validated_study_dir(plan_dir)
    plan = _read_json(root / "pilot_plan.json")
    samples = tuple(dict(row) for row in plan.get("samples", []))
    status_counts: dict[str, int] = {}
    for sample in samples:
        status = str(sample.get("status", "pending"))
        status_counts[status] = status_counts.get(status, 0) + 1

    accepted = [row for row in samples if bool(row.get("accepted_for_training"))]
    completed_count = sum(
        status_counts.get(status, 0) for status in ("completed", "quality_rejected")
    )
    metrics = _read_json(root / "model_metrics.json", default={})
    unseen = _read_json(root / "unseen_material_prediction.json", default={})
    plate = _read_json(root / "plate_validation_summary.json", default={})
    action = load_rve_action_status(root)
    config = plan.get("config", {})
    return RVEStudySnapshot(
        run_dir=root,
        name=str(config.get("name") or root.name),
        created_at=str(plan.get("created_at", "")),
        updated_at=str(plan.get("updated_at", plan.get("created_at", ""))),
        samples=samples,
        status_counts=status_counts,
        accepted_count=len(accepted),
        accepted_training_count=sum(
            row.get("split") == "training" for row in accepted
        ),
        accepted_external_count=sum(
            row.get("split") == "external_regular_array" for row in accepted
        ),
        completed_count=completed_count,
        remaining_count=max(0, len(samples) - completed_count),
        metrics=metrics,
        unseen_prediction=unseen,
        plate_validation=plate,
        action=action,
    )


def load_rve_action_status(plan_dir: Path | str) -> dict[str, Any]:
    """Return persistent background status and detect an interrupted app run."""

    root = _validated_study_dir(plan_dir)
    path = root / ACTION_STATUS_FILE
    status = _read_json(path, default={"status": "idle"})
    if status.get("status") not in ACTIVE_ACTION_STATES:
        return status

    with _BACKGROUND_LOCK:
        thread_matches = (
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
            "Workbench 后台进程已结束，研究数据仍保留；可检查样本状态后继续运行。"
        ),
    }
    _write_json_atomic(path, interrupted)
    return interrupted


def start_rve_study_action(
    plan_dir: Path | str,
    action: str,
) -> dict[str, Any]:
    """Start one guarded daemon task and return immediately to the UI."""

    global _ACTIVE_RUN_DIR, _ACTIVE_THREAD

    if action not in RVE_STUDY_ACTIONS:
        raise ValueError(f"Unsupported RVE study action: {action}")
    root = _validated_study_dir(plan_dir)
    snapshot = load_rve_study(root)
    _validate_action(snapshot, action)

    with _BACKGROUND_LOCK:
        if _ACTIVE_THREAD is not None and _ACTIVE_THREAD.is_alive():
            active_name = _ACTIVE_RUN_DIR.name if _ACTIVE_RUN_DIR else "unknown"
            raise RuntimeError(
                f"已有 RVE 后台任务正在运行：{active_name}。请等待其完成。"
            )
        status = {
            "schema_version": 1,
            "task_id": uuid.uuid4().hex,
            "action": action,
            "action_label": _ACTION_LABELS[action],
            "status": "queued",
            "study_dir": str(root),
            "created_at": _now(),
            "started_at": "",
            "finished_at": "",
            "error": "",
        }
        _write_json_atomic(root / ACTION_STATUS_FILE, status)
        thread = threading.Thread(
            target=_run_background_action,
            args=(root, action, status),
            name=f"rve-study-{action}",
            daemon=True,
        )
        _ACTIVE_RUN_DIR = root
        _ACTIVE_THREAD = thread
        thread.start()
    return status


def wait_for_rve_study_action(
    plan_dir: Path | str,
    *,
    timeout_seconds: float = 10.0,
    poll_seconds: float = 0.02,
) -> dict[str, Any]:
    """Wait for a task in tests or CLI integrations."""

    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while time.monotonic() <= deadline:
        status = load_rve_action_status(plan_dir)
        if status.get("status") in TERMINAL_ACTION_STATES:
            return status
        time.sleep(max(0.001, poll_seconds))
    raise TimeoutError(f"RVE study action did not finish within {timeout_seconds}s")


def build_rve_evidence_archive(plan_dir: Path | str) -> bytes:
    """Build a compact audit ZIP without ODB, CAE or pickled estimators."""

    root = _validated_study_dir(plan_dir)
    top_level = (
        "pilot_plan.json",
        "samples.csv",
        "pilot_dataset.csv",
        "model_metrics.json",
        "model_metrics.csv",
        "model_predictions.csv",
        "unseen_material_prediction.json",
        "plate_validation_summary.json",
        "pilot_result.json",
        "pathan_method_comparison_cn.md",
        "selected_model_prediction_vs_truth.png",
        ACTION_STATUS_FILE,
    )
    files = [root / name for name in top_level if (root / name).is_file()]
    for pattern in (
        "runs/*/rve_training_quality.json",
        "runs/*/rve_homogenization_summary.json",
    ):
        files.extend(path for path in root.glob(pattern) if path.is_file())

    buffer = io.BytesIO()
    with zipfile.ZipFile(
        buffer,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as archive:
        for path in sorted(set(files)):
            archive.write(path, arcname=path.relative_to(root).as_posix())
        archive.writestr(
            "EVIDENCE_BOUNDARY_CN.txt",
            (
                "本证据包用于审计 RVE->代理模型->带孔板数值闭环。\n"
                "不包含 ODB、CAE、INP 和 pickle 模型，也不代表独立实验验证。\n"
            ),
        )
    return buffer.getvalue()


def selected_model_rows(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten selected-model metrics for a UI table."""

    rows: list[dict[str, Any]] = []
    for target, payload in metrics.get("selected_models", {}).items():
        loocv = payload.get("loocv", {})
        external = payload.get("external_regular_array", {})
        rows.append(
            {
                "target": target,
                "model": payload.get("model"),
                "features": payload.get("feature_view"),
                "LOOCV MAPE (%)": loocv.get("mape_percent"),
                "external MAPE (%)": external.get("mape_percent"),
                "external R2": external.get("r2"),
            }
        )
    return rows


def unseen_material_rows(unseen: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten one external prediction into engineering-constant rows."""

    rows: list[dict[str, Any]] = []
    for target, payload in unseen.get("comparison", {}).items():
        rows.append(
            {
                "constant": target,
                "surrogate": payload.get("prediction"),
                "RVE truth": payload.get("truth"),
                "error (%)": payload.get("relative_error_percent"),
            }
        )
    return rows


def plate_comparison_rows(plate: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten paired macro-model results for display."""

    labels = {
        "max_mises_near_hole_mpa": "孔区最大 Mises (MPa)",
        "max_mises_mpa": "全局最大 Mises (MPa)",
        "max_axial_displacement": "最大轴向位移 (mm)",
        "max_displacement": "最大总位移 (mm)",
        "reaction_force_x_magnitude": "加载端反力幅值 (N)",
    }
    rows: list[dict[str, Any]] = []
    for key, payload in plate.get("comparison", {}).items():
        rows.append(
            {
                "metric": labels.get(key, key),
                "surrogate": payload.get("surrogate"),
                "RVE truth": payload.get("rve_truth"),
                "error (%)": payload.get("relative_error_percent"),
            }
        )
    return rows


def _run_background_action(
    root: Path,
    action: str,
    initial_status: dict[str, Any],
) -> None:
    global _ACTIVE_RUN_DIR, _ACTIVE_THREAD

    status = {
        **initial_status,
        "status": "running",
        "started_at": _now(),
    }
    _write_json_atomic(root / ACTION_STATUS_FILE, status)
    try:
        if action == ACTION_RUN_NEXT:
            result = run_rve_elastic_pilot_plan(
                root,
                max_samples=1,
                analyze=False,
                run_plate_validation=False,
            )
        elif action == ACTION_RUN_REMAINING:
            result = run_rve_elastic_pilot_plan(
                root,
                analyze=False,
                run_plate_validation=False,
            )
        elif action == ACTION_ANALYZE:
            build_rve_pilot_dataset(root)
            result = analyze_rve_elastic_pilot(
                root,
                run_plate_validation=False,
            )
        else:
            result = rerun_rve_pilot_plate_validation(root)
        final = {
            **status,
            "status": "completed",
            "finished_at": _now(),
            "result_status": result.result.get("status"),
            "result_summary": {
                key: value
                for key, value in result.result.items()
                if key
                in {
                    "status",
                    "training_sample_count",
                    "external_sample_count",
                    "report",
                }
            },
        }
    except Exception as exc:
        final = {
            **status,
            "status": "failed",
            "finished_at": _now(),
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=20),
        }
    try:
        _write_json_atomic(root / ACTION_STATUS_FILE, final)
    finally:
        with _BACKGROUND_LOCK:
            if _ACTIVE_RUN_DIR == root:
                _ACTIVE_RUN_DIR = None
                _ACTIVE_THREAD = None


def _validate_action(snapshot: RVEStudySnapshot, action: str) -> None:
    if snapshot.action_is_active:
        raise RuntimeError("该研究已有后台任务正在运行。")
    if action in {ACTION_RUN_NEXT, ACTION_RUN_REMAINING}:
        if snapshot.remaining_count <= 0:
            raise ValueError("全部 RVE 样本已经完成，无剩余样本可运行。")
    elif action == ACTION_ANALYZE:
        if not snapshot.can_analyze:
            raise ValueError("至少需要 4 个通过质量门的训练 RVE 标签。")
    elif action == ACTION_VALIDATE_PLATE and not snapshot.can_validate_plate:
        raise ValueError("请先完成代理模型分析并生成未见样本材料卡。")


def _validated_study_dir(plan_dir: Path | str) -> Path:
    root = Path(plan_dir).expanduser().resolve()
    if not (root / "pilot_plan.json").is_file():
        raise FileNotFoundError(f"RVE pilot plan not found: {root}")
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


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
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


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
