"""QSteer decision gates and held-out physics relations on recorded observations."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from edaq.interfaces.analysis import Quantity
from edaq.optimization.qsteer import QSteerStrategy


def problem():
    return SimpleNamespace(
        variables={
            "length": SimpleNamespace(initial=10.0, lower=2.0, upper=30.0, step=1.0, unit="mm"),
            "offset": SimpleNamespace(initial=-2.0, lower=-10.0, upper=0.0, step=0.1, unit="um"),
        },
        goals={
            "em.f": SimpleNamespace(
                target=Quantity(5.0, "GHz"), tolerance=Quantity(0.01, "GHz"), direction="target"
            )
        },
    )


def observation(length):
    return {
        "parameters": {"length": length, "offset": -2.0},
        "status": "evaluated",
        "score": abs(60 / length - 5),
        "metrics": {"em.f": {"value": 60 / length, "unit": "GHz"}},
    }


def test_v3_gates_and_secret_free_replay():
    def chat(prompt, *, model):
        assert model == "test" and "em.f" in prompt
        return {
            "design_variables": {
                "length": {"proposed": 25.0, "reason": "lengthen"},
                "offset": {"proposed": -20},
            },
        }, {"authorization": "should-not-be-logged"}

    values, evidence = QSteerStrategy(chat, model="test", max_step=0.22)(
        problem(), [observation(10)]
    )
    assert values == {"length": 12, "offset": -2.0}
    assert "should-not-be-logged" not in json.dumps(evidence, allow_nan=False)
    assert evidence["decisions"]["offset"]["gate"] == "bound_reject"
    assert evidence["decisions"]["length"]["gate"] == "step_limited"


@pytest.mark.parametrize("bad", [True, None, "12", float("nan"), float("inf")])
def test_invalid_value_is_rejected_and_ledger_is_json(bad):
    policy = QSteerStrategy(
        lambda *_a, **_k: {"design_variables": {"length": {"proposed": bad}}}, model="test"
    )
    values, evidence = policy(problem(), [observation(10)])
    assert values["length"] == 10 and evidence["decisions"]["length"]["gate"] == "invalid"
    json.dumps(evidence, allow_nan=False)


def test_relation_proposal_uses_unseen_holdouts():
    reply = {
        "design_variables": {"length": {"proposed": 10}},
        "relation": {
            "metric": "em.f",
            "variable": "length",
            "exponent": -1,
        },
    }

    def chat(prompt, **kwargs):
        if prompt.startswith("Nominate"):
            assert '"length": 11' not in prompt
            return reply["relation"]
        return reply

    policy = QSteerStrategy(chat, model="test", max_step=0.5, relations=True)
    rows = [observation(x) for x in (7, 8, 9, 10, 11)]
    values, evidence = policy(problem(), rows)
    assert evidence["relation"]["accepted"]
    assert values["length"] == 12
    reply["design_variables"]["offset"] = {"proposed": -1.5}
    values, evidence = policy(problem(), rows)
    assert not evidence["relation"]["applied"] and values["length"] == 10
    del reply["design_variables"]["offset"]
    rows[-1]["status"] = "rejected"
    assert not policy(problem(), rows)[1]["relation"]["accepted"]
    rows[-1]["status"] = "evaluated"
    rows[-1]["metrics"]["em.f"]["value"] *= 2
    assert not policy(problem(), rows)[1]["relation"]["accepted"]


@pytest.mark.skipif(not os.getenv("EDAQ_QSTEER_SOURCE"), reason="requires upstream QSteer raw run")
def test_upstream_eqdo1_gate_ledger():
    """Reproduce all 45 updates from the published experiment's original v3 replies."""
    directory = (
        Path(os.environ["EDAQ_QSTEER_SOURCE"]) / "data/history/20260827_200757_EQDO1_llm/llm_ledger"
    )
    responses = sorted(directory.glob("llm_response_*.json"))
    assert len(responses) == 9
    for path in responses:
        number = path.name.split("_")[2]
        prompt = next(directory.glob(f"llm_prompt_{number}_*.md")).read_text(encoding="utf-8")

        def section(anchor, prompt=prompt):
            return json.JSONDecoder().raw_decode(prompt.split(anchor, maxsplit=1)[1].strip())[0]

        limits = section("Physical constraints per variable (proposals outside are discarded):")
        initial = section("Propose a NEW value for each:")
        variables = {}
        for key, item in initial.items():
            unit = item["unit"]
            variables[key] = SimpleNamespace(
                initial=item["value"],
                step=None,
                unit=unit,
                lower=float(limits[key]["larger_than"].removesuffix(unit)),
                upper=float(limits[key]["smaller_than"].removesuffix(unit)),
            )
        simulated = section("Current simulated parameters:")
        targets = section("Target parameters:")
        goals = {
            k: SimpleNamespace(
                target=Quantity(value, "Hz"), tolerance=Quantity(1, "Hz"), direction="target"
            )
            for k, value in targets.items()
            if simulated.get(k) is not None
        }
        obs = {
            "parameters": {k: v.initial for k, v in variables.items()},
            "status": "evaluated",
            "score": 1.0,
            "metrics": {k: {"value": simulated[k], "unit": "Hz"} for k in goals},
        }
        reply = json.loads(path.read_text(encoding="utf-8"))
        expected = json.loads(
            next(directory.glob(f"llm_decision_{number}_*.json")).read_text(encoding="utf-8")
        )
        policy = QSteerStrategy(
            lambda *_a, proposal=reply["proposal"], **_k: proposal, model=reply["model"]
        )
        actual, _ = policy(SimpleNamespace(variables=variables, goals=goals), [obs])
        assert actual == pytest.approx(
            {k: float(d["after_gates"].split()[0]) for k, d in expected["decisions"].items()}
        )
