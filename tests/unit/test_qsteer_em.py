"""Regression checks for native geometry binding and the two-grid transmon handoff."""

from types import SimpleNamespace

import pytest

from edaq.interfaces import CalculationResult, Quantity
from edaq.optimization import CandidateRejected
from examples.qsteer_em import shunt_problem


def test_mesh_identity_and_convergence_gate():
    coarse, fine, spectrum = shunt_problem(SimpleNamespace(evaluate=lambda req: req)).stages
    a = coarse.prepare({"width": 180}, {})
    b = fine.prepare({"width": 180}, {})
    other = coarse.prepare({"width": 220}, {})
    assert a.identity != b.identity != other.identity
    assert a.model["components"] == b.model["components"]
    assert a.model["components"] != other.model["components"]

    def capacitance(req, value, names=("conductor_2",)):
        return CalculationResult(
            req.identity,
            req.context,
            {"C.1.1": Quantity(value, "fF")},
            "comsol",
            {"conductors": list(names), "study": "capacitance"},
        )

    parents = {"coarse": capacitance(a, 80), "fine": capacitance(b, 76)}
    with pytest.raises(CandidateRejected, match="mesh refinement"):
        spectrum.prepare({}, parents)
    parents["coarse"] = capacitance(a, 76.2, ("other",))
    with pytest.raises(CandidateRejected, match="floating electrode"):
        spectrum.prepare({}, parents)
    parents["coarse"] = capacitance(a, 76.2)
    result = spectrum.evaluate(spectrum.prepare({}, parents))
    assert result.evidence["mesh_request_ids"] == [a.identity, b.identity]
    assert result.evidence["source"] == b.identity
    assert 5 < result.outputs["f01"].to("GHz").value < 5.5
