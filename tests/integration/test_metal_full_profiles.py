"""The packaged-array project must honor each selected native qubit profile."""

import json

import pytest

from edaq.layout.project import LayoutProject, build_layout_project


def test_packaged_pocket_teeth_override_with_drive_flux_and_coupling(tmp_path):
    pytest.importorskip("qiskit_metal")
    recipe = LayoutProject(
        {
            "schema_version": 2,
            "name": "mixed_pockets",
            "topology": {
                "positions": {"Q0": [0, 0], "Q1": [1, 0], "Q2": [1, 1]},
                "edges": [["Q0", "Q1"], ["Q1", "Q2"]],
            },
            "profiles": {
                "packaged": {
                    "backend": "metal",
                    "strategy": "full",
                    "pitch_m": 0.004,
                    "model": "metal.qubits.TransmonPocket6",
                    "devices": {"Q1": "metal.qubits.TransmonPocketTeeth"},
                }
            },
        }
    )
    report = build_layout_project(recipe, "packaged", tmp_path)
    checks = report["extracted_connectivity"]
    assert all(check["passed"] and check["nets_checked"] == 15 for check in checks)
    verified = json.loads((tmp_path / "verification.json").read_text())
    assert verified["geometry_passed"] and verified["qubit_profiles"] == {
        "Q0": "TransmonPocket6",
        "Q1": "TransmonPocketTeeth",
        "Q2": "TransmonPocket6",
    }
    assert verified["drive_lines"] == verified["flux_lines"] == verified["resonators"] == 3
    targets = json.loads((tmp_path / "field_targets.json").read_text())
    assert {(t["mechanism"], t["target"]) for t in targets if t["source"] == "Q1"} == {
        ("capacitive_projection", "D_Q1"),
        ("inductive_projection", "F_Q1"),
        ("capacitive_projection", "R_Q1"),
    }
