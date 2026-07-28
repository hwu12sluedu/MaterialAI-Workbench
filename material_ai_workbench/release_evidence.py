"""Packaged, read-only evidence for the public research workflow."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

RESOURCE_NAME = "release_evidence.json"
REQUIRED_GATE_IDS = {
    "external_benchmark",
    "parameter_surrogate",
    "plate_propagation",
}


def load_release_evidence() -> dict[str, Any]:
    """Load and validate the evidence snapshot shipped with the application."""
    resource = resources.files("material_ai_workbench.resources").joinpath(
        RESOURCE_NAME
    )
    with resource.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if int(payload.get("schema_version", 0)) != 1:
        raise ValueError("Unsupported release evidence schema.")
    gates = payload.get("gates")
    if not isinstance(gates, list):
        raise ValueError("Release evidence must contain a gate list.")
    gate_ids = {str(gate.get("gate_id")) for gate in gates if isinstance(gate, dict)}
    if gate_ids != REQUIRED_GATE_IDS:
        raise ValueError("Release evidence gate set is incomplete.")
    if any(gate.get("status") != "passed" for gate in gates):
        raise ValueError("Packaged release evidence contains an unpassed gate.")
    return payload
