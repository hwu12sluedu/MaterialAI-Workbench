import json

import numpy as np
import pytest

from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
    periodic_pair_distances,
    place_periodic_fibers,
    two_point_autocorrelation,
    validate_periodic_layout,
)


def test_periodic_generator_is_deterministic_and_non_overlapping():
    arguments = {
        "fiber_count": 12,
        "radius": 0.055,
        "minimum_gap": 0.004,
        "random_seed": 17,
    }
    first = place_periodic_fibers(**arguments)
    second = place_periodic_fibers(**arguments)
    quality = validate_periodic_layout(
        first,
        radius=arguments["radius"],
        minimum_gap=arguments["minimum_gap"],
    )

    assert np.allclose(first, second)
    assert quality["centers_in_primary_cell"] is True
    assert quality["periodic_minimum_image_checked"] is True
    assert quality["no_overlap"] is True


def test_minimum_image_detects_fibers_across_opposite_edges():
    first = np.asarray([[0.02, 0.50]])
    second = np.asarray([[0.98, 0.50]])

    distance = periodic_pair_distances(first, second)[0, 0]

    assert distance == pytest.approx(0.04)


def test_two_point_zero_lag_equals_binary_phase_fraction():
    phase = np.zeros((16, 16), dtype=np.uint8)
    phase[2:6, 4:12] = 1

    correlation = two_point_autocorrelation(phase)

    assert correlation[8, 8] == pytest.approx(float(np.mean(phase)))


def test_generate_periodic_sve_writes_auditable_artifacts(tmp_path):
    result = generate_periodic_sve(
        PeriodicSVEConfig(
            output_dir=tmp_path,
            target_vf=0.24,
            fiber_count=14,
            raster_size=64,
            random_seed=23,
        )
    )
    layout = json.loads(result.layout_path.read_text(encoding="utf-8"))
    features = np.load(result.feature_path)

    assert result.phase_map_csv.is_file()
    assert result.preview_path.is_file()
    assert layout["quality"]["no_overlap"] is True
    assert layout["quality"]["analytical_vf"] == pytest.approx(0.24)
    assert layout["quality"]["abaqus_labels_available"] is False
    assert features["phase_map"].shape == (64, 64)
    assert features["two_point_correlation"].shape == (64, 64)
    assert abs(layout["quality"]["raster_vf"] - 0.24) < 0.02


def test_impossible_periodic_packing_fails_with_actionable_message():
    with pytest.raises(RuntimeError, match="reduce target_vf"):
        place_periodic_fibers(
            fiber_count=12,
            radius=0.14,
            minimum_gap=0.02,
            random_seed=7,
            max_attempts_per_fiber=100,
        )
