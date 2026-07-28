"""Constitutive reconstruction and quality gates for six-load-case RVE data."""

from __future__ import annotations

import json
import math
from typing import Any, Mapping, Sequence

import numpy as np

LOAD_CASE_ORDER = ("EXX", "EYY", "EZZ", "GXY", "GXZ", "GYZ")
STRESS_COMPONENT_ORDER = ("S11", "S22", "S33", "S12", "S13", "S23")
STRAIN_COMPONENT_ORDER = ("E11", "E22", "E33", "G12", "G13", "G23")
ENGINEERING_CONSTANT_KEYS = (
    "E1",
    "E2",
    "E3",
    "nu12",
    "nu13",
    "nu23",
    "G12",
    "G13",
    "G23",
)


class HomogenizationDataError(ValueError):
    """Raised when six-load-case RVE data cannot define a constitutive tensor."""


def assemble_homogenized_stiffness(
    rows: Sequence[Mapping[str, Any]],
    *,
    symmetry_tolerance: float = 0.05,
    orthotropic_coupling_tolerance: float = 0.05,
    condition_number_limit: float = 1.0e10,
) -> dict[str, Any]:
    """Recover a 6x6 stiffness tensor from averaged stress and strain states.

    Each load case contributes one column to the macroscopic stress matrix and
    one column to the macroscopic engineering-strain matrix. Solving
    ``Sigma = C @ Epsilon`` remains valid when transverse strains are free, as
    in the legacy kinematic RVE jobs; it does not assume that each case is a
    perfectly pure unit-strain column.
    """

    indexed = _index_rows(rows)
    stress_columns: list[np.ndarray] = []
    strain_columns: list[np.ndarray] = []
    averaging_methods: set[str] = set()
    warnings: list[str] = []

    for case_name in LOAD_CASE_ORDER:
        row = indexed[case_name]
        status = str(row.get("status", "ok")).lower()
        if status != "ok":
            raise HomogenizationDataError(
                f"load case {case_name} is not usable: status={status}"
            )
        stress_columns.append(
            _component_vector(
                row.get("average_stress_components_mpa"),
                STRESS_COMPONENT_ORDER,
                field_name=f"{case_name}.average_stress_components_mpa",
            )
        )
        strain_columns.append(_strain_vector(row, case_name))
        averaging_method = str(row.get("averaging_method", "")).strip()
        if averaging_method:
            averaging_methods.add(averaging_method)
        averaging_warning = str(row.get("averaging_warning", "")).strip()
        if averaging_warning:
            warnings.append(f"{case_name}: {averaging_warning}")

    stress_matrix = np.column_stack(stress_columns)
    strain_matrix = np.column_stack(strain_columns)
    if not np.all(np.isfinite(stress_matrix)) or not np.all(np.isfinite(strain_matrix)):
        raise HomogenizationDataError(
            "stress or strain matrix contains non-finite values"
        )

    strain_condition = float(np.linalg.cond(strain_matrix))
    if not math.isfinite(strain_condition) or strain_condition > condition_number_limit:
        raise HomogenizationDataError(
            "macroscopic strain states are not independent enough to recover stiffness "
            f"(condition number={strain_condition:.6g})"
        )

    raw_stiffness = np.linalg.solve(strain_matrix.T, stress_matrix.T).T
    symmetrized_stiffness = 0.5 * (raw_stiffness + raw_stiffness.T)
    stiffness_norm = max(float(np.linalg.norm(raw_stiffness, ord="fro")), 1.0e-30)
    symmetry_error = float(
        np.linalg.norm(raw_stiffness - raw_stiffness.T, ord="fro") / stiffness_norm
    )
    stiffness_condition = float(np.linalg.cond(symmetrized_stiffness))
    eigenvalues = np.linalg.eigvalsh(symmetrized_stiffness)
    max_abs_eigenvalue = max(float(np.max(np.abs(eigenvalues))), 1.0)
    positive_definite = bool(float(np.min(eigenvalues)) > max_abs_eigenvalue * 1.0e-10)

    coupling_block = np.block(
        [
            [np.zeros((3, 3)), symmetrized_stiffness[:3, 3:]],
            [symmetrized_stiffness[3:, :3], np.zeros((3, 3))],
        ]
    )
    coupling_ratio = float(
        np.linalg.norm(coupling_block, ord="fro")
        / max(float(np.linalg.norm(symmetrized_stiffness, ord="fro")), 1.0e-30)
    )

    gates = {
        "six_independent_load_cases": True,
        "finite_matrix": bool(np.all(np.isfinite(raw_stiffness))),
        "reciprocity_symmetry": bool(symmetry_error <= symmetry_tolerance),
        "positive_definite": positive_definite,
        "well_conditioned": bool(
            math.isfinite(stiffness_condition)
            and stiffness_condition <= condition_number_limit
        ),
        "orthotropic_normal_shear_coupling": bool(
            coupling_ratio <= orthotropic_coupling_tolerance
        ),
    }
    constitutive_matrix_valid = bool(
        gates["six_independent_load_cases"]
        and gates["finite_matrix"]
        and gates["reciprocity_symmetry"]
        and gates["positive_definite"]
        and gates["well_conditioned"]
    )
    material_card_ready = bool(
        constitutive_matrix_valid and gates["orthotropic_normal_shear_coupling"]
    )
    gates["constitutive_matrix_valid"] = constitutive_matrix_valid
    gates["material_card_ready"] = material_card_ready

    compliance: np.ndarray | None = None
    engineering_constants: dict[str, float] = {}
    if positive_definite and math.isfinite(stiffness_condition):
        compliance = np.linalg.inv(symmetrized_stiffness)
        engineering_constants = engineering_constants_from_compliance(compliance)

    return {
        "voigt_order": {
            "stress": list(STRESS_COMPONENT_ORDER),
            "strain": list(STRAIN_COMPONENT_ORDER),
            "load_cases": list(LOAD_CASE_ORDER),
        },
        "stress_matrix_mpa": stress_matrix.tolist(),
        "strain_matrix": strain_matrix.tolist(),
        "stiffness_matrix_raw_mpa": raw_stiffness.tolist(),
        "stiffness_matrix_symmetrized_mpa": symmetrized_stiffness.tolist(),
        "compliance_matrix_per_mpa": (
            compliance.tolist() if compliance is not None else []
        ),
        "engineering_constants": engineering_constants,
        "quality_metrics": {
            "strain_matrix_condition_number": strain_condition,
            "stiffness_matrix_condition_number": stiffness_condition,
            "symmetry_error_ratio": symmetry_error,
            "normal_shear_coupling_ratio": coupling_ratio,
            "eigenvalues_mpa": eigenvalues.tolist(),
            "symmetry_tolerance": float(symmetry_tolerance),
            "orthotropic_coupling_tolerance": float(orthotropic_coupling_tolerance),
            "condition_number_limit": float(condition_number_limit),
        },
        "quality_gates": gates,
        "averaging_methods": sorted(averaging_methods),
        "warnings": warnings,
    }


def engineering_constants_from_stiffness(
    stiffness_matrix_mpa: Sequence[Sequence[float]],
) -> dict[str, float]:
    """Return Abaqus engineering constants from a symmetric positive matrix."""

    stiffness = np.asarray(stiffness_matrix_mpa, dtype=float)
    _validate_square_matrix(stiffness, "stiffness_matrix_mpa")
    if not np.allclose(stiffness, stiffness.T, rtol=1.0e-8, atol=1.0e-8):
        raise HomogenizationDataError("stiffness matrix must be symmetric")
    eigenvalues = np.linalg.eigvalsh(stiffness)
    if float(np.min(eigenvalues)) <= 0.0:
        raise HomogenizationDataError("stiffness matrix must be positive definite")
    return engineering_constants_from_compliance(np.linalg.inv(stiffness))


def engineering_constants_from_compliance(
    compliance_matrix_per_mpa: Sequence[Sequence[float]] | np.ndarray,
) -> dict[str, float]:
    """Convert a compliance matrix to Abaqus orthotropic engineering constants."""

    compliance = np.asarray(compliance_matrix_per_mpa, dtype=float)
    _validate_square_matrix(compliance, "compliance_matrix_per_mpa")
    diagonal = np.diag(compliance)
    if np.any(diagonal <= 0.0):
        raise HomogenizationDataError(
            "compliance diagonal must be positive to calculate engineering constants"
        )

    constants = {
        "E1": 1.0 / compliance[0, 0],
        "E2": 1.0 / compliance[1, 1],
        "E3": 1.0 / compliance[2, 2],
        "nu12": -compliance[1, 0] / compliance[0, 0],
        "nu13": -compliance[2, 0] / compliance[0, 0],
        "nu23": -compliance[2, 1] / compliance[1, 1],
        "G12": 1.0 / compliance[3, 3],
        "G13": 1.0 / compliance[4, 4],
        "G23": 1.0 / compliance[5, 5],
        "nu21": -compliance[0, 1] / compliance[1, 1],
        "nu31": -compliance[0, 2] / compliance[2, 2],
        "nu32": -compliance[1, 2] / compliance[2, 2],
    }
    return {key: float(value) for key, value in constants.items()}


def orthotropic_stiffness_from_engineering_constants(
    *,
    E1: float,
    E2: float,
    E3: float,
    nu12: float,
    nu13: float,
    nu23: float,
    G12: float,
    G13: float,
    G23: float,
) -> np.ndarray:
    """Build an orthotropic stiffness matrix for tests and analytical checks."""

    values = (E1, E2, E3, G12, G13, G23)
    if any(not math.isfinite(value) or value <= 0.0 for value in values):
        raise HomogenizationDataError(
            "elastic and shear moduli must be finite and positive"
        )
    poisson_values = (nu12, nu13, nu23)
    if any(not math.isfinite(value) for value in poisson_values):
        raise HomogenizationDataError("Poisson ratios must be finite")

    compliance = np.zeros((6, 6), dtype=float)
    compliance[0, 0] = 1.0 / E1
    compliance[1, 1] = 1.0 / E2
    compliance[2, 2] = 1.0 / E3
    compliance[3, 3] = 1.0 / G12
    compliance[4, 4] = 1.0 / G13
    compliance[5, 5] = 1.0 / G23
    compliance[1, 0] = compliance[0, 1] = -nu12 / E1
    compliance[2, 0] = compliance[0, 2] = -nu13 / E1
    compliance[2, 1] = compliance[1, 2] = -nu23 / E2
    eigenvalues = np.linalg.eigvalsh(compliance)
    if float(np.min(eigenvalues)) <= 0.0:
        raise HomogenizationDataError(
            "engineering constants do not define a positive-definite compliance matrix"
        )
    return np.linalg.inv(compliance)


def _index_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    indexed: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        case_name = str(row.get("case", "")).upper().strip()
        if case_name not in LOAD_CASE_ORDER:
            continue
        if case_name in indexed:
            raise HomogenizationDataError(f"duplicate load case: {case_name}")
        indexed[case_name] = row
    missing = [case_name for case_name in LOAD_CASE_ORDER if case_name not in indexed]
    if missing:
        raise HomogenizationDataError("missing load cases: " + ", ".join(missing))
    return indexed


def _strain_vector(row: Mapping[str, Any], case_name: str) -> np.ndarray:
    value = row.get("average_strain_components")
    if not _is_missing_component_value(value):
        return _component_vector(
            value,
            STRAIN_COMPONENT_ORDER,
            field_name=f"{case_name}.average_strain_components",
        )

    applied = _finite_float(row.get("applied_macro_strain"))
    if applied is None or abs(applied) <= 1.0e-15:
        raise HomogenizationDataError(
            f"{case_name}.average_strain_components is missing and "
            "applied_macro_strain is unavailable"
        )
    vector = np.zeros(6, dtype=float)
    vector[LOAD_CASE_ORDER.index(case_name)] = applied
    return vector


def _component_vector(
    value: Any,
    labels: Sequence[str],
    *,
    field_name: str,
) -> np.ndarray:
    parsed = value
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except json.JSONDecodeError as exc:
            raise HomogenizationDataError(f"{field_name} is not valid JSON") from exc

    if isinstance(parsed, Mapping):
        raw = [parsed.get(label) for label in labels]
    elif (
        isinstance(parsed, Sequence) and not isinstance(parsed, (str, bytes))
    ) or isinstance(parsed, np.ndarray):
        raw = list(parsed)
    else:
        raise HomogenizationDataError(
            f"{field_name} must be a mapping or six-value sequence"
        )
    if len(raw) != 6:
        raise HomogenizationDataError(f"{field_name} must contain six components")

    numbers = [_finite_float(item) for item in raw]
    if any(item is None for item in numbers):
        raise HomogenizationDataError(
            f"{field_name} contains missing or non-finite components"
        )
    return np.asarray(numbers, dtype=float)


def _is_missing_component_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple)):
        return len(value) == 0
    return False


def _finite_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _validate_square_matrix(matrix: np.ndarray, name: str) -> None:
    if matrix.shape != (6, 6):
        raise HomogenizationDataError(f"{name} must have shape (6, 6)")
    if not np.all(np.isfinite(matrix)):
        raise HomogenizationDataError(f"{name} contains non-finite values")
