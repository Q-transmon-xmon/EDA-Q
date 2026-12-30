"""Budgeted candidate evaluation and revision-bound stage reuse."""

import copy
import json
import math
import shutil
from dataclasses import asdict
from pathlib import Path

from edaq.interfaces.analysis import (
    AnalysisContext,
    CalculationRequest,
    CalculationResult,
    Quantity,
    content_revision,
)

from .problem import CandidateRejected


def candidate_sequence(candidates):
    """Deterministic baseline; supply updates after the automatically evaluated initial design."""
    sequence = tuple(copy.deepcopy(list(candidates)))

    def propose(problem, history):
        index = len(history) - 1
        if index >= len(sequence):
            raise StopIteration
        return sequence[index], {"strategy": "candidate_sequence", "index": index}

    return propose


def coordinate_search(problem, history):
    """Probe untried bounded coordinates around the best point, halving the search radius."""
    ranked = [row for row in history if row["status"] == "evaluated"]
    center = (
        min(ranked, key=lambda row: row["score"])["parameters"]
        if ranked
        else {name: v.initial for name, v in problem.variables.items()}
    )
    seen = {tuple(row["parameters"][k] for k in problem.variables) for row in history}
    for level in range(2, 54):
        for name, v in problem.variables.items():
            radius = (v.upper - v.lower) * 2.0**-level
            for sign in (1, -1):
                value = min(v.upper, max(v.lower, center[name] + sign * radius))
                if v.step is not None:
                    limit = math.floor((v.upper - v.lower) / v.step + 1e-9)
                    tick = min(limit, max(0, round((value - v.lower) / v.step)))
                    value = min(v.upper, v.lower + tick * v.step)
                candidate = {**center, name: value}
                if tuple(candidate[k] for k in problem.variables) not in seen:
                    return candidate, {
                        "strategy": "coordinate_search",
                        "variable": name,
                        "radius": radius,
                    }
    raise StopIteration


def _save(path, record):
    def canonical(value):
        if isinstance(value, (set, frozenset)):
            return sorted(value)
        if isinstance(value, Path):
            return str(value)
        raise TypeError(f"Unsupported checkpoint value: {type(value).__name__}")

    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False, default=canonical) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _interrupted(log, state, operation, exc):
    # Provider exception messages can contain credentials or request headers.
    state.update(status="interrupted", failure={"operation": operation, "type": type(exc).__name__})
    _save(log, state)


def _restore(payload):
    return CalculationResult(
        **{
            **payload,
            "context": AnalysisContext(**payload["context"]),
            "outputs": {key: Quantity(**item) for key, item in payload["outputs"].items()},
        }
    )


def _check_result(result, req, identity):
    if (
        not isinstance(result, CalculationResult)
        or result.request_id != identity
        or req.identity != identity
        or result.context != req.context
        or result.schema_version != req.schema_version
        or not result.backend
        or any(not isinstance(v, Quantity) for v in result.outputs.values())
    ):
        raise ValueError("Stage result must match its unmodified calculation request and context")


def run_optimization(
    problem,
    strategy,
    *,
    max_trials,
    directory,
    stage_budgets=None,
    resume_from=None,
    reuse_from=None,
):
    """Evaluate candidates, saving run.json and validated stage results in a new directory.

    Each proposal overlays the last evaluated point. A trial includes rejected candidates.
    Stage budgets count attempted backend calls, including interrupted and failed calls.
    Resume into a fresh directory from a checkpoint of the same problem revision. A pending
    expensive call may be retried against the remaining budget. Resume inherits stage limits
    unless explicitly overridden by name. Infrastructure exceptions propagate after recording
    the interruption. reuse_from optionally seeds a fresh
    search with matching physical results (e.g. revised goals); its history is not imported.
    """
    budgets = dict(stage_budgets or {})
    names = {s.name for s in problem.stages}
    if type(max_trials) is not int or max_trials < 1:
        raise ValueError("max_trials must be a positive integer")
    if budgets.keys() - names or any(type(n) is not int or n < 0 for n in budgets.values()):
        raise ValueError("Invalid stage budgets")
    schema = {
        "name": problem.name,
        "version": problem.version,
        "variables": {k: asdict(v) for k, v in problem.variables.items()},
        "goals": {k: asdict(v) for k, v in problem.goals.items()},
        "stages": [(s.name, s.variables, s.needs) for s in problem.stages],
    }
    revision = content_revision(schema)
    root = Path(directory)
    reuse = None
    if reuse_from is not None:
        reuse = Path(reuse_from) / "results"
        if not reuse.is_dir():
            raise ValueError("No result cache in reuse_from")
    state = {
        "schema_version": 1,
        "problem_revision": revision,
        "problem": schema,
        "history": [],
        "best": None,
        "stage_calls": dict.fromkeys(names, 0),
        "pending": None,
    }
    if resume_from is not None:
        source = Path(resume_from)
        state = _read(source / "run.json")
        if state["schema_version"] != 1 or state["problem_revision"] != revision:
            raise ValueError("Checkpoint problem revision differs")
        budgets = {**state["stage_budgets"], **budgets}
        if max_trials < len(state["history"]) or any(
            state["stage_calls"][k] > v for k, v in budgets.items()
        ):
            raise ValueError("Resume budgets must cover work already performed")
    root.mkdir(parents=True, exist_ok=False)
    cache = root / "results"
    if resume_from is None:
        cache.mkdir()
    else:
        shutil.copytree(source / "results", cache)
    state.pop("failure", None)
    state.update(status="running", max_trials=max_trials, stage_budgets=budgets)
    log = root / "run.json"
    _save(log, state)
    history = state["history"]
    while len(history) < max_trials:
        if state["best"] is not None and state["best"]["score"] <= 1:
            break
        if state["pending"] is None:
            previous = next(
                (r["parameters"] for r in reversed(history) if r["status"] == "evaluated"),
                {k: v.initial for k, v in problem.variables.items()},
            )
            if not history:
                patch, decision = {}, {"strategy": "initial"}
            else:
                try:
                    patch, decision = strategy(problem, copy.deepcopy(history))
                except StopIteration:
                    state["status"] = "strategy_exhausted"
                    break
                except Exception as exc:
                    _interrupted(log, state, "strategy", exc)
                    raise
            if not isinstance(patch, dict) or patch.keys() - problem.variables.keys():
                raise ValueError("Strategy must return updates for declared design variables")
            trial = {
                "iteration": len(history),
                "parameters": {**previous, **patch},
                "decision": decision,
                "metrics": {},
                "stages": {},
                "score": None,
            }
            state["pending"] = trial
            _save(log, state)
        trial = state["pending"]
        results: dict[str, CalculationResult] = {}
        operation = "parameters"
        try:
            params = {k: v._check(trial["parameters"][k]) for k, v in problem.variables.items()}
            for stage in problem.stages:
                operation = stage.name
                inputs = {k: params[k] for k in stage.variables}
                parents = {k: results[k] for k in stage.needs}
                req = stage.prepare(inputs, copy.deepcopy(parents))
                if not isinstance(req, CalculationRequest):
                    raise TypeError(f"{stage.name} must prepare a CalculationRequest")
                identity = req.identity
                key = content_revision(
                    {
                        "problem": [problem.name, problem.version],
                        "stage": stage.name,
                        "inputs": inputs,
                        "needs": {k: trial["stages"][k]["key"] for k in parents},
                        "request": identity,
                    }
                )
                path = cache / (key + ".json")
                if reuse is not None and not path.exists() and (reuse / path.name).is_file():
                    shutil.copyfile(reuse / path.name, path)
                hit = path.exists()
                if hit:
                    stored = _read(path)
                    if (
                        stored["key"] != key
                        or content_revision(stored["request"]) != identity
                        or content_revision(stored["result"]) != stored["digest"]
                    ):
                        raise ValueError("Cached result checksum mismatch")
                    result = _restore(stored["result"])
                else:
                    if (
                        stage.name in budgets
                        and state["stage_calls"][stage.name] >= budgets[stage.name]
                    ):
                        state["status"] = "stage_budget"
                        _save(log, state)
                        return state
                    state["stage_calls"][stage.name] += 1
                    _save(log, state)
                    result = stage.evaluate(req)
                _check_result(result, req, identity)
                if stage.validate is not None:
                    stage.validate(copy.deepcopy(result))
                if not hit:
                    payload = asdict(result)
                    _save(
                        path,
                        {
                            "key": key,
                            "request": asdict(req),
                            "digest": content_revision(payload),
                            "result": payload,
                        },
                    )
                trial["stages"][stage.name] = {
                    "key": key,
                    "request_id": identity,
                    "backend": result.backend,
                    "cache_hit": hit,
                    "revision": req.context.revision,
                }
                trial["metrics"].update(
                    {f"{stage.name}.{k}": asdict(v) for k, v in result.outputs.items()}
                )
                results[stage.name] = result
            operation = "score"
            errors = {
                k: g._error(Quantity(**trial["metrics"][k])) for k, g in problem.goals.items()
            }
            trial.update(status="evaluated", score=max(errors.values()), normalized_errors=errors)
            if state["best"] is None or trial["score"] < state["best"]["score"]:
                state["best"] = trial
        except CandidateRejected as exc:
            trial.update(status="rejected", reason=str(exc))
        except Exception as exc:
            _interrupted(log, state, operation, exc)
            raise
        history.append(trial)
        state["pending"] = None
        _save(log, state)
    if state["best"] is not None and state["best"]["score"] <= 1:
        state["status"] = "target_met"
    elif state["status"] == "running":
        state["status"] = "trial_budget"
    _save(log, state)
    return state
