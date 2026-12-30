"""Process evidence gates solver calls and is tied to the current layout."""

from dataclasses import replace

import pytest

from edaq.core import Design
from edaq.electromagnetics.qualification import qualify_em
from edaq.interfaces.analysis import (
    AnalysisContext,
    BackendUnavailable,
    CalculationResult,
    CalculationService,
)
from edaq.pdk.providers import ReferenceTestProvider, with_technology
from edaq.pdk.qualification import ProcessEvidence, qualify_process


def fixture_evidence(design):
    return ProcessEvidence(
        source="test-only evidence fixture",
        stackup=tuple(
            {"chip": chip, "material": material, "thickness_m": thickness, "semantic_layer": layer}
            for chip in design.chips
            for material, thickness, layer in (("Si", 500e-6, None), ("Al", 100e-9, "base_metal"))
        ),
        materials={
            "Si": {
                "kind": "dielectric",
                "relative_permittivity": 11.45,
                "loss_tangent": 1e-6,
                "source": "fixture",
            },
            "Al": {
                "kind": "superconductor",
                "relative_permittivity": 1,
                "loss_tangent": 0,
                "london_depth_m": 50e-9,
                "source": "fixture",
            },
        },
        junction={
            "model": "test",
            "source": "fixture",
            "critical_current_A": 20e-9,
            "capacitance_F": 1e-15,
        },
        bonding={
            "model": "test",
            "source": "fixture",
            "die_gap_m": 10e-6,
            "alignment_tolerance_m": 1e-6,
        },
        ground_return={
            "model": "test",
            "source": "fixture",
            "layout_revision": AnalysisContext.for_layout(design).revision,
            "validation_reference": "fixture",
        },
    )


def fixture_design(name):
    return Design(name, pdk=with_technology(ReferenceTestProvider(), status="engineering_review"))


def test_incomplete_and_stale_evidence_do_not_qualify():
    design = fixture_design("process_fixture")
    evidence = fixture_evidence(design)
    assert qualify_process(design, evidence, geometry_passed=True)["status"] == "engineering_review"
    assert (
        qualify_process(design, replace(evidence, bonding={}), geometry_passed=True)["status"]
        == "unqualified"
    )
    design.variables["changed"] = "1um"
    report = qualify_process(design, evidence, geometry_passed=True)
    assert (
        "ground_return: evidence belongs to another layout revision" in report["missing_evidence"]
    )
    assert report["fabrication_released"] is False
    design.metadata["ground_contact_plan"] = {"physical_contacts_created": False}
    reserved_only = qualify_process(design, fixture_evidence(design), geometry_passed=True)
    assert "physical bonding geometry for ground reservations" in reserved_only["missing_evidence"]


def test_em_inputs_gate_registered_backend_and_enforce_selection():
    calls = []

    class FixtureBackend:
        name = "test-only-backend"
        operations = frozenset({"electromagnetics.solve"})

        def evaluate(self, request):
            calls.append(request.identity)
            return CalculationResult(
                request.identity, request.context, {}, self.name, {"test_only": True}
            )

    design = fixture_design("em_fixture")
    service = CalculationService([FixtureBackend()])
    with pytest.raises(ValueError, match="process inputs"):
        qualify_em(design, [], service=service)
    evidence = fixture_evidence(design)
    with pytest.raises(ValueError, match="mesh and convergence"):
        qualify_em(design, [], service=service, evidence=evidence)
    with pytest.raises(BackendUnavailable, match="Requested EM backend"):
        qualify_em(design, [], service=service, evidence=evidence, backend="different")
    assert not calls
    mesh = {
        "solver": "test-only-backend",
        "max_element_m": 10e-6,
        "convergence": {"relative_tolerance": 1e-3, "max_passes": 8},
    }
    result = qualify_em(design, [], service=service, evidence=evidence, mesh_policy=mesh)
    assert calls == [result.request_id]
