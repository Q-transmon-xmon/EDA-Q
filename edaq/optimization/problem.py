"""Contracts for reusable local and coupled design studies."""

import math
from collections.abc import Callable
from dataclasses import dataclass

from edaq.interfaces.analysis import Quantity


class CandidateRejected(ValueError):  # noqa: N818 - physical trial outcome
    """An infeasible design or an untrusted physical observation; continue the search."""


def _number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class Variable:
    """A numeric coordinate in one declared unit, optionally gridded from its lower bound."""

    initial: float
    lower: float
    upper: float
    unit: str
    step: float | None = None

    def __post_init__(self):
        Quantity(1, self.unit)
        if not all(_number(v) for v in (self.lower, self.upper)) or self.lower >= self.upper:
            raise ValueError("Variable bounds must be finite and strictly increasing")
        if self.step is not None and (not _number(self.step) or self.step <= 0):
            raise ValueError("Grid spacing must be finite and positive")
        self._check(self.initial)

    def _check(self, value):
        if not _number(value) or not self.lower <= value <= self.upper:
            raise CandidateRejected(f"Value outside [{self.lower}, {self.upper}] {self.unit}")
        if self.step is not None:
            index = (value - self.lower) / self.step
            if not math.isclose(index, round(index), rel_tol=0, abs_tol=1e-7):
                raise CandidateRejected(f"Value is off the {self.step} {self.unit} grid")
        return float(value)


@dataclass(frozen=True)
class Goal:
    """A desired value or one-sided limit with an absolute, unit-bearing tolerance."""

    target: Quantity
    tolerance: Quantity
    direction: str = "target"

    def __post_init__(self):
        if self.tolerance.to(self.target.unit).value <= 0:
            raise ValueError("Goal tolerance must be strictly positive")
        if self.direction not in {"target", "at_least", "at_most"}:
            raise ValueError(f"Unknown goal direction {self.direction!r}")

    def _error(self, observed):
        delta = observed.to(self.target.unit).value - self.target.value
        if self.direction == "at_least":
            delta = min(0.0, delta)
        if self.direction == "at_most":
            delta = max(0.0, delta)
        return abs(delta) / self.tolerance.to(self.target.unit).value


@dataclass(frozen=True)
class Stage:
    """Prepare a physical request from declared inputs, evaluate it, then validate evidence.

    The validator raises CandidateRejected for failed quality/physics checks. Include
    the selected backend, solver configuration and physical model in request identity.
    """

    name: str
    variables: tuple[str, ...]
    needs: tuple[str, ...]
    prepare: Callable
    evaluate: Callable
    validate: Callable | None = None


@dataclass(frozen=True)
class OptimizationProblem:
    """Versioned variable/goal schema and stages in dependency order.

    Change version for revised callbacks, solver versions, validation policy or fixed inputs.
    Stage outputs are addressed as stage.output, including dotted backend metric names.
    """

    name: str
    variables: dict[str, Variable]
    goals: dict[str, Goal]
    stages: tuple[Stage, ...]
    version: str = "1"

    def __post_init__(self):
        if not self.name or not self.version or not self.variables or not self.goals:
            raise ValueError("Specify a named, versioned problem with variables and goals")
        known: set[str] = set()
        used: set[str] = set()
        for stage in self.stages:
            if not stage.name.isidentifier() or stage.name in known:
                raise ValueError("Stage names must be unique identifiers")
            if set(stage.variables) - self.variables.keys() or set(stage.needs) - known:
                raise ValueError(f"Unknown variables or forward dependencies in {stage.name}")
            if (
                not callable(stage.prepare)
                or not callable(stage.evaluate)
                or (stage.validate is not None and not callable(stage.validate))
            ):
                raise TypeError("Stage callbacks must be callable")
            known.add(stage.name)
            used.update(stage.variables)
        if used != self.variables.keys():
            raise ValueError("Every design variable must be consumed by at least one stage")
        for key in self.goals:
            name, _, metric = key.partition(".")
            if name not in known or not metric:
                raise ValueError(f"Unknown stage or missing metric in {key}")
