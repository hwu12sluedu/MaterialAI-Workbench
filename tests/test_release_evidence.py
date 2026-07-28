from material_ai_workbench.release_evidence import (
    REQUIRED_GATE_IDS,
    load_release_evidence,
)


def test_packaged_release_evidence_is_complete_and_within_gates() -> None:
    evidence = load_release_evidence()

    assert evidence["release"] == "0.4.0"
    assert evidence["summary"]["real_abaqus_jobs"] == 94
    assert {gate["gate_id"] for gate in evidence["gates"]} == REQUIRED_GATE_IDS
    assert all(
        float(gate["observed"]) <= float(gate["tolerance"])
        for gate in evidence["gates"]
    )
    assert "不是独立实验验证" in evidence["claim_boundary"]
