import numpy as np
import pytest

from material_ai_workbench.rve_homogenization import (
    LOAD_CASE_ORDER,
    STRAIN_COMPONENT_ORDER,
    STRESS_COMPONENT_ORDER,
    HomogenizationDataError,
    assemble_homogenized_stiffness,
    orthotropic_stiffness_from_engineering_constants,
)


def _rows_from_constitutive_matrix(
    stiffness: np.ndarray,
    strain_matrix: np.ndarray | None = None,
) -> list[dict]:
    if strain_matrix is None:
        strain_matrix = np.eye(6) * 1.0e-3
    stress_matrix = stiffness @ strain_matrix
    rows = []
    for index, case_name in enumerate(LOAD_CASE_ORDER):
        rows.append(
            {
                "case": case_name,
                "status": "ok",
                "applied_macro_strain": float(strain_matrix[index, index]),
                "average_stress_components_mpa": dict(
                    zip(STRESS_COMPONENT_ORDER, stress_matrix[:, index])
                ),
                "average_strain_components": dict(
                    zip(STRAIN_COMPONENT_ORDER, strain_matrix[:, index])
                ),
                "averaging_method": "ivol_weighted",
            }
        )
    return rows


def test_isotropic_matrix_recovers_engineering_constants_not_c11():
    elastic_modulus = 70_000.0
    poisson_ratio = 0.30
    shear_modulus = elastic_modulus / (2.0 * (1.0 + poisson_ratio))
    stiffness = orthotropic_stiffness_from_engineering_constants(
        E1=elastic_modulus,
        E2=elastic_modulus,
        E3=elastic_modulus,
        nu12=poisson_ratio,
        nu13=poisson_ratio,
        nu23=poisson_ratio,
        G12=shear_modulus,
        G13=shear_modulus,
        G23=shear_modulus,
    )

    result = assemble_homogenized_stiffness(_rows_from_constitutive_matrix(stiffness))
    constants = result["engineering_constants"]

    assert result["quality_gates"]["material_card_ready"]
    assert constants["E1"] == pytest.approx(elastic_modulus)
    assert constants["nu12"] == pytest.approx(poisson_ratio)
    assert constants["G12"] == pytest.approx(shear_modulus)
    assert constants["E1"] != pytest.approx(stiffness[0, 0])


def test_orthotropic_matrix_recovers_constants_from_non_pure_load_states():
    expected = {
        "E1": 130_000.0,
        "E2": 9_000.0,
        "E3": 10_000.0,
        "nu12": 0.28,
        "nu13": 0.25,
        "nu23": 0.31,
        "G12": 5_000.0,
        "G13": 4_500.0,
        "G23": 3_400.0,
    }
    stiffness = orthotropic_stiffness_from_engineering_constants(**expected)
    strain_matrix = np.eye(6) * 1.0e-3
    strain_matrix[1, 0] = -2.0e-4
    strain_matrix[2, 0] = -1.5e-4
    strain_matrix[0, 1] = -4.0e-5
    strain_matrix[2, 1] = -2.2e-4
    strain_matrix[0, 2] = -3.0e-5
    strain_matrix[1, 2] = -2.5e-4
    strain_matrix[4, 3] = 2.0e-5
    strain_matrix[3, 4] = -1.0e-5

    result = assemble_homogenized_stiffness(
        _rows_from_constitutive_matrix(stiffness, strain_matrix)
    )

    assert result["quality_gates"]["material_card_ready"]
    for key, value in expected.items():
        assert result["engineering_constants"][key] == pytest.approx(value)


def test_missing_case_and_legacy_diagonal_only_rows_are_rejected():
    stiffness = np.eye(6) * 10_000.0
    rows = _rows_from_constitutive_matrix(stiffness)

    with pytest.raises(HomogenizationDataError, match="missing load cases"):
        assemble_homogenized_stiffness(rows[:-1])

    legacy_rows = [
        {
            "case": case_name,
            "status": "ok",
            "effective_modulus_mpa": 10_000.0,
        }
        for case_name in LOAD_CASE_ORDER
    ]
    with pytest.raises(HomogenizationDataError, match="average_stress_components"):
        assemble_homogenized_stiffness(legacy_rows)


def test_singular_strain_states_are_rejected():
    stiffness = np.eye(6) * 10_000.0
    strain_matrix = np.eye(6) * 1.0e-3
    strain_matrix[:, -1] = strain_matrix[:, -2]

    with pytest.raises(HomogenizationDataError, match="not independent"):
        assemble_homogenized_stiffness(
            _rows_from_constitutive_matrix(stiffness, strain_matrix)
        )


def test_asymmetric_or_indefinite_stiffness_fails_quality_gates():
    asymmetric = np.eye(6) * 10_000.0
    asymmetric[0, 1] = 3_000.0
    asymmetric_result = assemble_homogenized_stiffness(
        _rows_from_constitutive_matrix(asymmetric),
        symmetry_tolerance=0.01,
    )
    assert not asymmetric_result["quality_gates"]["reciprocity_symmetry"]
    assert not asymmetric_result["quality_gates"]["material_card_ready"]

    indefinite = np.eye(6) * 10_000.0
    indefinite[-1, -1] = -1_000.0
    indefinite_result = assemble_homogenized_stiffness(
        _rows_from_constitutive_matrix(indefinite)
    )
    assert not indefinite_result["quality_gates"]["positive_definite"]
    assert not indefinite_result["quality_gates"]["material_card_ready"]


def test_normal_shear_coupling_blocks_orthotropic_material_card_mapping():
    coupled = np.eye(6) * 10_000.0
    coupled[0, 3] = coupled[3, 0] = 2_000.0

    result = assemble_homogenized_stiffness(
        _rows_from_constitutive_matrix(coupled),
        orthotropic_coupling_tolerance=0.01,
    )

    assert result["quality_gates"]["constitutive_matrix_valid"]
    assert not result["quality_gates"]["orthotropic_normal_shear_coupling"]
    assert not result["quality_gates"]["material_card_ready"]


def test_numpy_component_vectors_are_supported():
    stiffness = np.eye(6) * 12_000.0
    rows = _rows_from_constitutive_matrix(stiffness)
    for row in rows:
        row["average_stress_components_mpa"] = np.asarray(
            list(row["average_stress_components_mpa"].values())
        )
        row["average_strain_components"] = np.asarray(
            list(row["average_strain_components"].values())
        )

    result = assemble_homogenized_stiffness(rows)

    assert result["quality_gates"]["material_card_ready"]
    assert result["engineering_constants"]["E1"] == pytest.approx(12_000.0)
