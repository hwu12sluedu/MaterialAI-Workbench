"""Random geometrically periodic 2D statistical volume elements."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg", force=True)

import matplotlib.pyplot as plt
import numpy as np

from material_ai_workbench.config import WORKSPACE_ROOT

PERIODIC_SVE_ROOT = WORKSPACE_ROOT / "periodic_sves"


@dataclass
class PeriodicSVEConfig:
    """Configuration for one two-phase periodic circular-fiber SVE."""

    name: str = "random_periodic_sve"
    output_dir: Path = PERIODIC_SVE_ROOT
    target_vf: float = 0.30
    fiber_count: int = 20
    cell_size: float = 1.0
    minimum_gap: float = 0.002
    raster_size: int = 128
    random_seed: int = 20260726
    max_attempts_per_fiber: int = 20_000


@dataclass(frozen=True)
class PeriodicSVEResult:
    """Generated artifacts and quality summary."""

    run_dir: Path
    layout_path: Path
    phase_map_csv: Path
    feature_path: Path
    preview_path: Path
    summary: dict[str, Any]


def generate_periodic_sve(
    config: PeriodicSVEConfig | None = None,
) -> PeriodicSVEResult:
    """Generate one reproducible non-overlapping periodic fiber realization."""

    cfg = config or PeriodicSVEConfig()
    _validate_config(cfg)
    root = _unique_dir(Path(cfg.output_dir), cfg.name)
    root.mkdir(parents=True, exist_ok=False)

    radius = math.sqrt(
        cfg.target_vf * cfg.cell_size**2 / (cfg.fiber_count * math.pi)
    )
    centers = place_periodic_fibers(
        fiber_count=cfg.fiber_count,
        radius=radius,
        cell_size=cfg.cell_size,
        minimum_gap=cfg.minimum_gap,
        random_seed=cfg.random_seed,
        max_attempts_per_fiber=cfg.max_attempts_per_fiber,
    )
    validation = validate_periodic_layout(
        centers,
        radius=radius,
        cell_size=cfg.cell_size,
        minimum_gap=cfg.minimum_gap,
    )
    phase_map = rasterize_periodic_fibers(
        centers,
        radius=radius,
        cell_size=cfg.cell_size,
        raster_size=cfg.raster_size,
    )
    two_point = two_point_autocorrelation(phase_map)
    raster_vf = float(np.mean(phase_map))
    analytical_vf = float(cfg.fiber_count * math.pi * radius**2 / cfg.cell_size**2)
    quality = {
        **validation,
        "analytical_vf": analytical_vf,
        "raster_vf": raster_vf,
        "raster_vf_absolute_error": abs(raster_vf - cfg.target_vf),
        "two_point_zero_lag": float(
            two_point[cfg.raster_size // 2, cfg.raster_size // 2]
        ),
        "phase_map_is_binary": bool(
            np.all(np.logical_or(phase_map == 0, phase_map == 1))
        ),
        "geometry_ready_for_meshing": bool(validation["no_overlap"]),
        "abaqus_labels_available": False,
    }
    layout = {
        "schema_version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "generator": "periodic_random_sequential_adsorption",
        "claim_boundary": (
            "This artifact is a geometrically periodic random phase map. "
            "It has not yet been solved in Abaqus and contains no FE labels."
        ),
        "config": _json_ready(asdict(cfg)),
        "fiber_radius": radius,
        "centers": centers.tolist(),
        "quality": quality,
    }

    layout_path = root / "periodic_sve_layout.json"
    phase_map_csv = root / "phase_map.csv"
    feature_path = root / "two_point_features.npz"
    preview_path = root / "periodic_sve_preview.png"
    layout_path.write_text(
        json.dumps(layout, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _write_phase_map_csv(
        phase_map_csv,
        phase_map,
        cell_size=cfg.cell_size,
    )
    np.savez_compressed(
        feature_path,
        phase_map=phase_map.astype(np.uint8),
        two_point_correlation=two_point,
        centers=centers,
        fiber_radius=np.asarray([radius], dtype=float),
    )
    _plot_periodic_sve(
        preview_path,
        centers,
        radius=radius,
        cell_size=cfg.cell_size,
        target_vf=cfg.target_vf,
        raster_vf=raster_vf,
    )
    return PeriodicSVEResult(
        run_dir=root,
        layout_path=layout_path,
        phase_map_csv=phase_map_csv,
        feature_path=feature_path,
        preview_path=preview_path,
        summary=layout,
    )


def place_periodic_fibers(
    *,
    fiber_count: int,
    radius: float,
    cell_size: float = 1.0,
    minimum_gap: float = 0.0,
    random_seed: int = 0,
    max_attempts_per_fiber: int = 20_000,
) -> np.ndarray:
    """Place circular fibers using toroidal minimum-image distances."""

    if fiber_count <= 0:
        raise ValueError("fiber_count must be positive")
    if radius <= 0.0 or 2.0 * radius + minimum_gap >= cell_size:
        raise ValueError("fiber radius is incompatible with the periodic cell")
    rng = np.random.default_rng(random_seed)
    centers: list[np.ndarray] = []
    required_distance = 2.0 * radius + minimum_gap
    for index in range(fiber_count):
        for _ in range(max_attempts_per_fiber):
            candidate = rng.uniform(0.0, cell_size, size=2)
            if not centers:
                centers.append(candidate)
                break
            existing = np.vstack(centers)
            distances = periodic_pair_distances(
                existing,
                candidate[None, :],
                cell_size=cell_size,
            ).reshape(-1)
            if bool(np.all(distances >= required_distance - 1.0e-12)):
                centers.append(candidate)
                break
        else:
            raise RuntimeError(
                "Could not place all periodic fibers without overlap. "
                f"Placed {index}/{fiber_count}; reduce target_vf, fiber_count "
                "or minimum_gap."
            )
    return np.vstack(centers)


def periodic_pair_distances(
    first: np.ndarray,
    second: np.ndarray,
    *,
    cell_size: float = 1.0,
) -> np.ndarray:
    """Return all pair distances under the periodic minimum-image convention."""

    a = np.asarray(first, dtype=float)
    b = np.asarray(second, dtype=float)
    if a.ndim != 2 or b.ndim != 2 or a.shape[1] != 2 or b.shape[1] != 2:
        raise ValueError("first and second must have shape (n, 2)")
    delta = np.abs(a[:, None, :] - b[None, :, :])
    delta = np.minimum(delta, cell_size - delta)
    return np.sqrt(np.sum(delta**2, axis=2))


def validate_periodic_layout(
    centers: np.ndarray,
    *,
    radius: float,
    cell_size: float = 1.0,
    minimum_gap: float = 0.0,
) -> dict[str, Any]:
    """Check bounds and cross-boundary overlap for a periodic layout."""

    points = np.asarray(centers, dtype=float)
    if points.ndim != 2 or points.shape[1] != 2 or len(points) == 0:
        raise ValueError("centers must have shape (n, 2)")
    in_bounds = bool(np.all(points >= 0.0) and np.all(points < cell_size))
    if len(points) == 1:
        minimum_distance: float | None = None
        minimum_surface_gap: float | None = None
        no_overlap = True
    else:
        distances = periodic_pair_distances(points, points, cell_size=cell_size)
        np.fill_diagonal(distances, np.inf)
        minimum_distance = float(np.min(distances))
        minimum_surface_gap = minimum_distance - 2.0 * radius
        no_overlap = bool(
            minimum_distance >= 2.0 * radius + minimum_gap - 1.0e-12
        )
    required_distance = 2.0 * radius + minimum_gap
    return {
        "centers_in_primary_cell": in_bounds,
        "minimum_periodic_center_distance": minimum_distance,
        "required_center_distance": required_distance,
        "minimum_surface_gap": minimum_surface_gap,
        "no_overlap": no_overlap,
        "periodic_minimum_image_checked": True,
    }


def rasterize_periodic_fibers(
    centers: np.ndarray,
    *,
    radius: float,
    cell_size: float = 1.0,
    raster_size: int = 128,
) -> np.ndarray:
    """Rasterize fibers on a torus so opposite edges match geometrically."""

    if raster_size < 8:
        raise ValueError("raster_size must be at least 8")
    coordinates = (np.arange(raster_size, dtype=float) + 0.5) / raster_size
    coordinates *= cell_size
    y_grid, z_grid = np.meshgrid(coordinates, coordinates, indexing="ij")
    fiber = np.zeros((raster_size, raster_size), dtype=np.uint8)
    for center_y, center_z in np.asarray(centers, dtype=float):
        dy = np.abs(y_grid - center_y)
        dz = np.abs(z_grid - center_z)
        dy = np.minimum(dy, cell_size - dy)
        dz = np.minimum(dz, cell_size - dz)
        fiber[(dy**2 + dz**2) <= radius**2] = 1
    return fiber


def two_point_autocorrelation(phase_map: np.ndarray) -> np.ndarray:
    """Compute the periodic two-point autocorrelation of a binary phase."""

    phase = np.asarray(phase_map, dtype=float)
    if phase.ndim != 2 or phase.size == 0:
        raise ValueError("phase_map must be a non-empty 2D array")
    spectrum = np.fft.fft2(phase)
    correlation = np.fft.ifft2(spectrum * np.conjugate(spectrum)).real
    correlation /= float(phase.size)
    return np.fft.fftshift(correlation)


def _validate_config(config: PeriodicSVEConfig) -> None:
    if not 0.01 <= config.target_vf <= 0.60:
        raise ValueError("target_vf must be between 0.01 and 0.60")
    if config.fiber_count < 1:
        raise ValueError("fiber_count must be positive")
    if config.cell_size <= 0.0:
        raise ValueError("cell_size must be positive")
    if config.minimum_gap < 0.0:
        raise ValueError("minimum_gap cannot be negative")
    if config.raster_size < 8:
        raise ValueError("raster_size must be at least 8")
    if config.max_attempts_per_fiber < 1:
        raise ValueError("max_attempts_per_fiber must be positive")


def _write_phase_map_csv(
    path: Path,
    phase_map: np.ndarray,
    *,
    cell_size: float,
) -> None:
    size_y, size_z = phase_map.shape
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=(
                "ix",
                "iy",
                "iz",
                "x",
                "y",
                "z",
                "phase_code",
                "phase",
            ),
        )
        writer.writeheader()
        for iy in range(size_y):
            for iz in range(size_z):
                is_fiber = bool(phase_map[iy, iz])
                writer.writerow(
                    {
                        "ix": 0,
                        "iy": iy,
                        "iz": iz,
                        "x": 0.5,
                        "y": (iy + 0.5) / size_y * cell_size,
                        "z": (iz + 0.5) / size_z * cell_size,
                        "phase_code": 2 if is_fiber else 0,
                        "phase": "fiber" if is_fiber else "matrix",
                    }
                )


def _plot_periodic_sve(
    path: Path,
    centers: np.ndarray,
    *,
    radius: float,
    cell_size: float,
    target_vf: float,
    raster_vf: float,
) -> None:
    figure, axis = plt.subplots(figsize=(6.2, 6.2))
    axis.set_facecolor("#f7f8fa")
    for center_y, center_z in centers:
        for offset_y in (-cell_size, 0.0, cell_size):
            for offset_z in (-cell_size, 0.0, cell_size):
                circle = plt.Circle(
                    (center_y + offset_y, center_z + offset_z),
                    radius,
                    facecolor="#2f6fdd",
                    edgecolor="#173c78",
                    linewidth=0.7,
                )
                axis.add_patch(circle)
    axis.set_xlim(0.0, cell_size)
    axis.set_ylim(0.0, cell_size)
    axis.set_aspect("equal")
    axis.set_xlabel("Y / cell size")
    axis.set_ylabel("Z / cell size")
    axis.set_title(
        "Random geometrically periodic SVE\n"
        f"target Vf={target_vf:.3f}, raster Vf={raster_vf:.3f}"
    )
    axis.grid(False)
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def _unique_dir(root: Path, name: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(
        character if character.isalnum() or character in "-_" else "_"
        for character in name
    ).strip("_")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = root / f"{stamp}_{safe_name or 'periodic_sve'}"
    suffix = 2
    while candidate.exists():
        candidate = root / f"{stamp}_{safe_name or 'periodic_sve'}_{suffix}"
        suffix += 1
    return candidate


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
