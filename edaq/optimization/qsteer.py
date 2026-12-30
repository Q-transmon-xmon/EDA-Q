"""QSteer-style unit-aware proposals for EDA-Q design optimizations."""

import json
import math
from statistics import mean, median

from edaq.interfaces.analysis import Quantity


def _quantity(q):
    return {"value": q.value, "unit": q.unit}


def _round_on_grid(variable, proposed, old, max_step):
    if not _numeric(proposed):
        return old, "invalid"
    if not variable.lower <= proposed <= variable.upper:
        return old, "bound_reject"
    # A zero-valued coordinate has no relative scale. Use its design window.
    limit = (abs(old) or variable.upper - variable.lower) * max_step
    lo = max(variable.lower, old - limit)
    hi = min(variable.upper, old + limit)
    value = max(lo, min(hi, proposed))
    gate = "step_limited" if value != proposed else "accepted"
    if variable.step:
        grid = variable.step
        # Include exactly representable mathematical endpoints after float conversion.
        low_index = math.ceil((lo - variable.lower) / grid - 1e-10)
        high_index = math.floor((hi - variable.lower) / grid + 1e-10)
        index = max(low_index, min(high_index, round((value - variable.lower) / grid)))
        value = min(variable.upper, max(variable.lower, variable.lower + index * grid))
    return value, gate


def _numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def _reply(chat, prompt, model):
    response = chat(prompt, model=model)
    proposal = response[0] if isinstance(response, tuple) else response
    if not isinstance(proposal, dict):
        raise ValueError("QSteer requires a JSON object from the model")
    return proposal


def _safe_json(value):
    """Preserve rejected parsed JSON values in a strictly serializable ledger."""
    if isinstance(value, dict):
        return {k: _safe_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_safe_json(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _p1(problem, rows, nomination, current):
    """Validate one nominated power law against two subsequent independent probes."""
    if not isinstance(nomination, dict):
        return None, {"accepted": False, "reason": "no P1 nomination"}
    metric = nomination.get("metric")
    variable = nomination.get("variable")
    k = nomination.get("exponent")
    if (
        not isinstance(metric, str)
        or metric not in problem.goals
        or not isinstance(variable, str)
        or variable not in problem.variables
        or not _numeric(k)
        or k not in {-2, -1, -0.5, 0.5, 1, 2, 3}
    ):
        return None, {"accepted": False, "reason": "unknown relation, variable or metric"}
    goal = problem.goals[metric]
    if goal.target.value <= 0 or goal.direction != "target":
        return None, {"accepted": False, "reason": "P1 target must be positive and two-sided"}
    # Hold out the final two full records, even if one turns out to be unusable.
    train: list[tuple[float, float]] = []
    holdout: list[tuple[float, float]] = []
    for index, row in enumerate(rows):
        if row.get("status") != "evaluated" or not _numeric(row.get("score")):
            continue
        p = row["parameters"]
        if any(p[name] != current[name] for name in problem.variables if name != variable):
            continue
        measurement = row.get("metrics", {}).get(metric)
        if not measurement or p[variable] <= 0:
            continue
        y = Quantity(**measurement).to(goal.target.unit).value
        if y > 0:
            (train if index < len(rows) - 2 else holdout).append((p[variable], y))
    if (
        len({x for x, _ in train}) < 2
        or len({x for x, _ in holdout}) < 2
        or {x for x, _ in train} & {x for x, _ in holdout}
    ):
        return None, {"accepted": False, "reason": "insufficient independent one-variable probes"}
    xs, ys = zip(*train, strict=True)
    if max(xs) / min(xs) < 1.10:
        return None, {"accepted": False, "reason": "training span below ten percent"}
    log_a = mean(math.log(y) - k * math.log(x) for x, y in train)
    intercept = median(math.log(y) for y in ys)
    try:
        error = median(abs(math.expm1(log_a + k * math.log(x) - math.log(y))) for x, y in holdout)
        baseline = median(abs(math.expm1(intercept - math.log(y))) for _, y in holdout)
        predicted = math.exp((math.log(goal.target.value) - log_a) / k)
    except OverflowError:
        return None, {"accepted": False, "reason": "power law outside finite range"}
    ordered = sorted(train)
    signs = [
        k * (y2 - y1) > 0
        for (x1, y1), (x2, y2) in zip(ordered, ordered[1:], strict=False)
        if x1 != x2
    ]
    accepted = error <= 0.15 and error < baseline and mean(signs) >= 0.75
    evidence = {
        "accepted": accepted,
        "variable": variable,
        "metric": metric,
        "exponent": k,
        "holdout_relative_error": error,
        "constant_baseline_error": baseline,
        "training_points": len(train),
        "holdout_points": len(holdout),
    }
    return ((variable, predicted) if accepted else None), evidence


class QSteerStrategy:
    """Use a QSteer chat callback or replay with bounds, grid and step gates.

    The callable receives (problem, history) and returns absolute variable values
    plus a JSON decision record. The injected chat(prompt, model=...) may return
    a QSteer (proposal, payload) pair or a parsed proposal. With relations=True,
    a separate nomination call can propose a single-variable power law from the
    training prefix; two later observations are reserved for validation.
    """

    def __init__(self, chat, *, model, max_step=0.5, relations=False):
        if not callable(chat) or not isinstance(model, str) or not model.strip():
            raise ValueError("Supply a QSteer-compatible chat callable and model identifier")
        if not _numeric(max_step) or not 0 < max_step <= 1:
            raise ValueError("max_step must be a relative step in (0, 1]")
        self.chat = chat
        self.model = model
        self.max_step = max_step
        self.relations = relations

    def __call__(self, problem, history):
        valid = [
            row
            for row in history
            if row.get("status") == "evaluated"
            and _numeric(row.get("score"))
            and row.get("metrics")
        ]
        current = (
            min(valid, key=lambda row: row["score"])["parameters"]
            if valid
            else {name: var.initial for name, var in problem.variables.items()}
        )
        goals = {
            name: {
                "target": _quantity(goal.target),
                "tolerance": _quantity(goal.tolerance),
                "direction": goal.direction,
            }
            for name, goal in problem.goals.items()
        }
        variables = {
            name: {
                "value": current[name],
                "unit": var.unit,
                "min": var.lower,
                "max": var.upper,
                "grid": var.step,
            }
            for name, var in problem.variables.items()
        }
        observations = [
            {
                key: row[key]
                for key in ("parameters", "metrics", "status", "score", "reason")
                if key in row
            }
            for row in history
        ]
        state = {"goals": goals, "design_variables": variables, "history": observations[-6:]}
        prompt = (
            "Propose the next superconducting chip design. Values are absolute in each "
            "declared unit. Respect signed ranges and grid. Start from the best evaluated "
            "design shown in design_variables. Use the observed direction of response. "
            'Return JSON {"design_variables":{"name":{"proposed":number,"reason":"..."}},'
            '"rationale":"..."}. Unspecified variables are held.\n'
            + json.dumps(state, allow_nan=False)
        )
        relation = None
        evidence = {"strategy": "qsteer", "model": self.model, "max_step": self.max_step}
        if self.relations and len(history) >= 4:
            # The nomination model must not see holdout metrics, their scores, or a
            # best-design selection made using holdout metrics.
            nomination_prompt = (
                "Nominate one local law metric = a * variable ** exponent, or return {}. "
                "Choose an exponent from [-2,-1,-0.5,0.5,1,2,3]. Use JSON keys "
                "metric, variable, exponent. Training observations:\n"
                + json.dumps(observations[:-2], allow_nan=False)
            )
            nomination = _reply(self.chat, nomination_prompt, self.model)
            relation, diagnostics = _p1(problem, history, nomination, current)
            evidence["relation"] = {
                **diagnostics,
                "prompt": nomination_prompt,
                "nomination": _safe_json(nomination),
            }
        proposal = _reply(self.chat, prompt, self.model)
        updates = proposal.get("design_variables")
        if not isinstance(updates, dict) or updates.keys() - problem.variables.keys():
            raise ValueError("QSteer must propose declared design_variables only")
        if relation:
            for other, raw in updates.items():
                if other == relation[0]:
                    continue
                proposed = raw.get("proposed") if isinstance(raw, dict) else raw
                applied, _ = _round_on_grid(
                    problem.variables[other], proposed, current[other], self.max_step
                )
                if applied != current[other]:
                    evidence["relation"]["applied"] = False
                    evidence["relation"]["reason"] = "proposal changes other variables"
                    relation = None
                    break
            else:
                evidence["relation"]["applied"] = True
        result = {}
        decisions = {}
        for name, var in problem.variables.items():
            raw = updates.get(name)
            proposed = raw.get("proposed") if isinstance(raw, dict) else raw
            source = "model"
            if relation and relation[0] == name:
                proposed = relation[1]
                source = "verified_P1"
            if name not in updates and source == "model":
                result[name], gate = current[name], "unchanged"
            else:
                result[name], gate = _round_on_grid(var, proposed, current[name], self.max_step)
            decisions[name] = {
                "source": source,
                "gate": gate,
                "applied": result[name],
                "unit": var.unit,
            }
        evidence.update(prompt=prompt, proposal=_safe_json(proposal), decisions=decisions)
        return result, evidence
