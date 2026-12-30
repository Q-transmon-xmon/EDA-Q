import json
from dataclasses import replace

import pytest

from edaq.interfaces.analysis import (
    AnalysisContext,
    CalculationRequest,
    CalculationResult,
    Quantity,
)
from edaq.optimization import (
    CandidateRejected,
    Goal,
    OptimizationProblem,
    Stage,
    Variable,
    candidate_sequence,
    coordinate_search,
    run_optimization,
)


def test_new_objectives_reuse_physics_but_not_search_history(tmp_path):
    calls = []
    problem = make_problem(calls)
    run_optimization(problem, coordinate_search, max_trials=1, directory=tmp_path / "source")
    revised = replace(problem, goals={"circuit.freq": Goal(Quantity(3, "GHz"), Quantity(5, "MHz"))})
    result = run_optimization(
        revised,
        coordinate_search,
        max_trials=2,
        directory=tmp_path / "new",
        reuse_from=tmp_path / "source",
    )
    assert result["status"] == "target_met"
    assert result["stage_calls"] == {"layout": 0, "circuit": 0}
    assert result["history"][0]["decision"]["strategy"] == "initial"


def test_coordinate_search_skips_rejected_and_duplicate_grid_points(tmp_path):
    result = run_optimization(
        make_problem([]), coordinate_search, max_trials=18, directory=tmp_path / "search"
    )
    assert result["status"] == "target_met"
    points = [tuple(row["parameters"].items()) for row in result["history"]]
    assert len(set(points)) == len(points)


def make_problem(calls, *, stale=False):
    def request(p, upstream):
        return CalculationRequest(
            "layout",
            AnalysisContext("chip", "base", "test"),
            inputs={"width": Quantity(p["w"], "um")},
        )

    def layout(req):
        calls.append("layout")
        if req.inputs["width"].value == 1:
            raise CandidateRejected("clearance")
        return CalculationResult(
            req.identity, req.context, {"width": req.inputs["width"]}, "layout"
        )

    def circuit_request(p, upstream):
        geometry = upstream["layout"]
        return CalculationRequest(
            "solve",
            geometry.context,
            inputs={"w": geometry.outputs["width"], "l": Quantity(p["l"], "nH")},
            options={"source": geometry.request_id},
        )

    def solve(req):
        calls.append("solve")
        freq = req.inputs["w"].value + req.inputs["l"].value
        return CalculationResult(
            "stale" if stale else req.identity,
            req.context,
            {"freq": Quantity(freq, "GHz")},
            "circuit",
        )

    return OptimizationProblem(
        "demo",
        {"w": Variable(2, 1, 5, "um", 1), "l": Variable(1, 1, 4, "nH", 1)},
        {"circuit.freq": Goal(Quantity(5, "GHz"), Quantity(10, "MHz"))},
        (
            Stage("layout", ("w",), (), request, layout),
            Stage("circuit", ("l",), ("layout",), circuit_request, solve),
        ),
    )


def test_loop_cache_bounds_budget_and_resume(tmp_path):
    calls = []
    problem = make_problem(calls)
    seq = [{"w": 1}, {"l": 2}, {"l": 3}]
    a = run_optimization(problem, candidate_sequence(seq), max_trials=3, directory=tmp_path / "a")
    assert [t["status"] for t in a["history"]] == ["evaluated", "rejected", "evaluated"]
    assert a["best"]["parameters"] == {"w": 2, "l": 2}
    b = run_optimization(
        problem,
        candidate_sequence(seq),
        max_trials=4,
        directory=tmp_path / "b",
        resume_from=tmp_path / "a",
    )
    assert b["status"] == "target_met" and b["best"]["parameters"]["l"] == 3
    assert calls == ["layout", "solve", "layout", "solve", "solve"]
    with pytest.raises(ValueError, match="revision"):
        run_optimization(
            replace(problem, version="2"),
            candidate_sequence(seq),
            max_trials=4,
            directory=tmp_path / "c",
            resume_from=tmp_path / "a",
        )


def test_budget_and_stale_result(tmp_path):
    calls = []
    problem = make_problem(calls)
    result = run_optimization(
        problem,
        candidate_sequence([{"l": 3}]),
        max_trials=5,
        stage_budgets={"circuit": 1},
        directory=tmp_path / "budget",
    )
    assert result["status"] == "stage_budget" and calls.count("solve") == 1
    held = run_optimization(
        problem,
        candidate_sequence([]),
        max_trials=5,
        directory=tmp_path / "held",
        resume_from=tmp_path / "budget",
    )
    assert held["status"] == "stage_budget" and calls.count("solve") == 1
    recovered = run_optimization(
        problem,
        candidate_sequence([{"l": 3}]),
        max_trials=5,
        stage_budgets={"circuit": 2},
        directory=tmp_path / "resume",
        resume_from=tmp_path / "budget",
    )
    assert recovered["status"] == "target_met"
    with pytest.raises(ValueError, match="request"):
        run_optimization(
            make_problem([], stale=True),
            candidate_sequence([]),
            max_trials=1,
            directory=tmp_path / "stale",
        )


def test_solver_and_strategy_failures_can_resume(tmp_path):
    problem = make_problem([])
    layout, circuit = problem.stages

    def offline(*args):
        raise ConnectionError("private provider diagnostic")

    with pytest.raises(ConnectionError):
        run_optimization(
            replace(problem, stages=(layout, replace(circuit, evaluate=offline))),
            offline,
            directory=tmp_path / "failed",
            max_trials=2,
        )
    log = (tmp_path / "failed/run.json").read_text()
    failure = json.loads(log)
    assert "private provider diagnostic" not in log
    assert failure["failure"] == {"operation": "circuit", "type": "ConnectionError"}
    assert failure["pending"]["stages"]["layout"] and failure["status"] == "interrupted"
    with pytest.raises(ConnectionError):
        run_optimization(
            problem,
            offline,
            max_trials=2,
            directory=tmp_path / "retry",
            resume_from=tmp_path / "failed",
        )
    failure = json.loads((tmp_path / "retry/run.json").read_text())
    assert failure["failure"]["operation"] == "strategy"
    assert failure["stage_calls"] == {"layout": 1, "circuit": 2}
    recovered = run_optimization(
        problem,
        candidate_sequence([{"l": 3}]),
        max_trials=2,
        directory=tmp_path / "finished",
        resume_from=tmp_path / "retry",
    )
    assert recovered["status"] == "target_met" and "failure" not in recovered
