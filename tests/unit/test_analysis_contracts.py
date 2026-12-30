"""Shared units, request identity, revision isolation and explicit missing backends."""

from dataclasses import replace

import pytest
from pint.errors import DimensionalityError

from edaq.devices.design import DeviceDesignService
from edaq.electromagnetics import simulate_electromagnetics
from edaq.equivalent_circuit import calculate_equivalent_circuit
from edaq.interfaces.analysis import (
    AnalysisContext,
    BackendUnavailable,
    CalculationRequest,
    CalculationResult,
    CalculationService,
    Quantity,
)
from edaq.pdk.providers import ReferenceTestProvider
from edaq.topology import generate_topology


class EvaluationFixture:
    name = "test_evaluator"
    operations = frozenset({"device.characterize"})

    def evaluate(self, request):
        return CalculationResult(
            request.identity,
            request.context,
            {"coupling": Quantity(request.options["parameters"]["gap"] * 2, "MHz")},
            self.name,
            {"test_fixture": True},
        )


def test_device_candidate_selection_uses_explicit_backend_and_unit_conversion():
    service = CalculationService([EvaluationFixture()])
    device_design = DeviceDesignService(ReferenceTestProvider(), service)
    best = device_design.optimize(
        "test.island",
        candidates=[{"gap": 10}, {"gap": 20}],
        metric="coupling",
        target=Quantity(0.04, "GHz"),
    )
    assert best.parameters == {"gap": 20} and best.error == pytest.approx(0)
    assert best.result.evidence["test_fixture"]


def test_unimplemented_modules_fail_without_producing_fake_results():
    graph = generate_topology(rows=1, columns=1)
    with pytest.raises(BackendUnavailable, match="equivalent_circuit.solve"):
        calculate_equivalent_circuit(
            graph.select_models(), pdk=ReferenceTestProvider(), service=CalculationService()
        )


def test_revision_and_physical_unit_mismatches_reject_results():
    class Stale(EvaluationFixture):
        def evaluate(self, request):
            return replace(
                super().evaluate(request), context=replace(request.context, revision="stale")
            )

    context = AnalysisContext("Q00", "revision", "process")
    request = CalculationRequest(
        "device.characterize", context, options={"parameters": {"gap": 10}}
    )
    with pytest.raises(ValueError, match="another request"):
        CalculationService([Stale()]).evaluate(request)
    with pytest.raises(DimensionalityError):
        Quantity(1, "GHz").to("um")


def test_layout_context_changes_when_geometry_changes():
    pytest.importorskip("klayout.db")
    from shapely.geometry import box

    from edaq.layout import build_layout, place_topology

    graph = generate_topology(rows=1, columns=1)
    design = build_layout(
        graph.select_models(qubit="test.island"), place_topology(graph), pdk=ReferenceTestProvider()
    )
    before = AnalysisContext.for_layout(design)
    design.get_component("Q00").add_geometry(box(0, 0, 1e-6, 1e-6), "base_metal")
    assert AnalysisContext.for_layout(design).revision != before.revision
    before_material = AnalysisContext.for_layout(design)
    design.chips["quantum"]["material"] = "sapphire"
    assert AnalysisContext.for_layout(design) != before_material
    with pytest.raises(BackendUnavailable, match="electromagnetics.solve"):
        simulate_electromagnetics(design, service=CalculationService())


def test_solver_receives_the_actual_model_and_rejects_mutated_requests():
    graph = generate_topology(rows=1, columns=2)

    class InspectBackend:
        name = "model_inspection_fixture"
        operations = frozenset({"equivalent_circuit.solve"})

        def evaluate(self, request):
            assert len(request.model["topology"]["devices"]) == 2
            assert len(request.model["topology"]["couplings"]) == 1
            assert request.model["technology"]["name"] == request.context.process
            return CalculationResult(request.identity, request.context, {}, self.name)

    service = CalculationService([InspectBackend()])
    calculate_equivalent_circuit(
        graph.select_models(qubit="test.island", coupler="floating_bridge"),
        pdk=ReferenceTestProvider(),
        service=service,
    )

    class Mutating(EvaluationFixture):
        def evaluate(self, request):
            request.options["parameters"]["gap"] = 20
            return super().evaluate(request)

    request = CalculationRequest(
        "device.characterize",
        AnalysisContext("Q", "v", "test"),
        options={"parameters": {"gap": 10}},
    )
    with pytest.raises(ValueError, match="another request"):
        CalculationService([Mutating()]).evaluate(request)
    with pytest.raises(TypeError, match="inputs must declare"):
        CalculationRequest("device.characterize", request.context, inputs={"frequency": 6e9})
