"""Geometry-to-circuit revision and observable regressions for the local readout example."""

# ruff: noqa: E402 -- Skip this integration example before importing optional dependencies.
import json
from dataclasses import asdict, replace

import pytest

kdb = pytest.importorskip("klayout.db")
pytest.importorskip("scipy")

from edaq.optimization import CandidateRejected, QSteerStrategy, run_optimization
from edaq.pdk.kqcircuits.catalog import _root
from edaq.pdk.qfoundry import pdk_root
from examples.qsteer_readout import (
    ReadoutModel,
    ReadoutParameters,
    circuit_result,
    driven_result,
    geometry_result,
    readout_problem,
    save_readout_candidate,
)


@pytest.fixture(scope="module")
def initial_geometry():
    try:
        pdk_root()
        _root()
    except FileNotFoundError as exc:
        pytest.skip(str(exc))
    return geometry_result(ReadoutParameters())


def test_local_and_joint_stages_use_identical_layout(initial_geometry):
    length = readout_problem(layout_only=True)
    joint = readout_problem()
    assert [s.name for s in length.stages] == ["layout"]
    assert [s.name for s in joint.stages] == ["layout", "circuit", "driven"]
    geometry = length.stages[0]
    request = geometry.prepare({"span_um": 1100.0}, {})
    full = joint.stages[0].prepare(asdict(ReadoutParameters()), {})
    assert full.identity == request.identity
    result = geometry.evaluate(request)
    assert result.outputs == initial_geometry.outputs
    assert result.evidence["layout_revision"] == initial_geometry.context.revision


def test_circuit_sensitivities_and_half_power(initial_geometry):
    initial = ReadoutParameters()
    base = circuit_result(initial, initial_geometry)
    driven = driven_result(base)
    assert driven.context == base.context == initial_geometry.context
    lo, hi = driven.evidence["half_power_hz"]
    assert lo < base.outputs["fr"].value < hi
    assert driven.evidence["transmitted_power"] == pytest.approx([0.5, 0.0, 0.5], abs=1e-8)
    width = driven.outputs["kappa_ext_over_2pi"].to("Hz").value
    assert width == pytest.approx(hi - lo)
    assert width == pytest.approx(base.outputs["kappa_ext_over_2pi"].value, rel=0.005)
    assert base.outputs["f01"].to("GHz").value == pytest.approx(4.829785, rel=2e-5)
    assert base.outputs["chi"].to("kHz").value == pytest.approx(-158.646, rel=2e-5)
    for param, value, metric in (
        ("span_um", 1150, "fr"),
        ("island_height_um", 90, "f01"),
        ("coupling_um", 290, "kappa_ext_over_2pi"),
    ):
        candidate = replace(initial, **{param: value})
        geometry = geometry_result(candidate)
        assert geometry.context.revision != initial_geometry.context.revision
        circuit = circuit_result(candidate, geometry)
        if metric == "kappa_ext_over_2pi":
            assert driven_result(circuit).outputs[metric].value > width
        else:
            assert circuit.outputs[metric].value < base.outputs[metric].value
    with pytest.raises(ValueError, match="another readout candidate"):
        circuit_result(replace(initial, span_um=1150), initial_geometry)
    with pytest.raises(CandidateRejected, match="detuning"):
        circuit_result(initial, initial_geometry, ReadoutModel(ej_over_h_ghz=24))


def test_joint_replay_rebuilds_accepted_mask(tmp_path, initial_geometry):
    target = {"span_um": 1150, "island_height_um": 90, "coupling_um": 290}

    def replay(prompt, *, model):
        state = json.loads(prompt.splitlines()[-1])
        assert model == "fixture"
        assert state["history"][0]["metrics"]["layout.length"]["value"] > 0
        return {"design_variables": target}

    out = tmp_path / "run"
    run = run_optimization(
        readout_problem(), QSteerStrategy(replay, model="fixture"), max_trials=2, directory=out
    )
    assert run["status"] == "target_met"
    assert run["stage_calls"] == dict.fromkeys(("layout", "circuit", "driven"), 2)
    best = run["best"]
    assert best["parameters"] == target
    assert best["decision"]["strategy"] == "qsteer"
    assert best["metrics"]["circuit.fr"]["value"] / 1e9 == pytest.approx(6.01217, abs=1e-4)
    assert best["metrics"]["driven.kappa_ext_over_2pi"]["value"] / 1e6 == pytest.approx(
        1.71652, abs=1e-4
    )
    recipe = save_readout_candidate(run, out)
    assert recipe == json.loads((out / "local-recipe.json").read_text(encoding="utf-8"))
    assert recipe["mask_readback"] and not recipe["fabrication_released"]
    assert recipe["layout_revision"] == best["stages"]["circuit"]["revision"]
    assert recipe["layout_revision"] != initial_geometry.context.revision
    layout = kdb.Layout()
    layout.read(str(out / "local-assembly.oas"))
    assert {layer.layer for layer in layout.layer_infos()} == {1, 2, 4, 10}
