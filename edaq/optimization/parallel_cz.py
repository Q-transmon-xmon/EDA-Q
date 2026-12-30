"""Waveform selection and refinement for the calibrated parallel-CZ layer."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from edaq.equivalent_circuit.parallel_cz import (
    ParallelCZEvaluation,
    ParallelCZMetrics,
    ParallelCZModel,
)


@dataclass(frozen=True)
class ParallelCZOptimization:
    """The selected command, its evaluations and the unsuppressed reference."""

    name: str
    knots: tuple[float, ...]
    evaluation: ParallelCZEvaluation
    baseline: ParallelCZMetrics
    candidates: dict[str, ParallelCZEvaluation]


def optimize_parallel_cz(
    waveforms: Mapping[str, Sequence[float]] | None = None,
    *,
    model: ParallelCZModel | None = None,
    include_noise: bool = True,
    recalibration_s: float = 1000.0,
    refinement_evaluations: int = 0,
) -> ParallelCZOptimization:
    """Select the highest design-band fidelity, breaking ties by lower crosstalk.

    Supply custom feasible knot sequences or use the reference waveform bank.
    A positive refinement budget varies the interior knots of the best candidate
    within the reference hardware limits. The optional open-system calculation
    evaluates the selected waveform.
    """
    if not isinstance(refinement_evaluations, int) or refinement_evaluations < 0:
        raise ValueError("The waveform refinement budget must be a nonnegative integer")
    if model is None:
        model = ParallelCZModel()
    if waveforms is None:
        waveforms = model.reference_waveforms
    commands = {name: tuple(map(float, knots)) for name, knots in waveforms.items()}
    candidates = {name: model.evaluate(knots) for name, knots in commands.items()}
    converged = [name for name, result in candidates.items() if result.convergence_guard_passed]
    if not converged:
        raise ValueError("No waveform passed the propagation convergence guard")
    name = min(
        converged,
        key=lambda key: (-candidates[key].design.fidelity, candidates[key].design.crosstalk),
    )
    result = candidates[name]
    if refinement_evaluations:
        knots, refined = _refine(model, commands[name], result, refinement_evaluations)
        if refined is not result:
            name = f"{name} (refined)"
            while name in candidates:
                name += " (refined)"
            commands[name], candidates[name] = knots, refined
            result = refined
    if include_noise:
        result = model.evaluate(commands[name], include_noise=True, recalibration_s=recalibration_s)
    return ParallelCZOptimization(name, commands[name], result, model.baseline, candidates)


def _refine(
    model: ParallelCZModel,
    knots: tuple[float, ...],
    initial: ParallelCZEvaluation,
    budget: int,
) -> tuple[tuple[float, ...], ParallelCZEvaluation]:
    from scipy.optimize import minimize

    from edaq.equivalent_circuit._parallel_cz._m3e_echo_waveform import (
        GAMMA_STATIC,
        K_NOISE,
        PHI_CAP,
        SLEW_MAX,
        T_NS,
    )

    best_knots, best = knots, initial
    max_step = SLEW_MAX * T_NS / (len(knots) - 1)
    start = np.asarray(knots[1:-1])
    step = np.copysign(min(0.001, max_step / 4), -start)
    vertices = start + np.diag(step)
    peak = float(np.max(np.abs(start)))
    if peak > 0:
        # A common gain change can correct a coherent phase offset on all drive lines.
        slew_step = float(np.max(np.abs(np.diff(knots))))
        scale = 1.01 if 1.01 * peak <= PHI_CAP and 1.01 * slew_step <= max_step else 0.99
        pivot = int(np.argmax(np.abs(start)))
        vertices = np.vstack((scale * start, np.delete(vertices, pivot, axis=0)))
    simplex = np.vstack((start, vertices))

    def objective(interior):
        nonlocal best_knots, best
        command = (0.0, *map(float, interior), 0.0)
        excess = float(np.max(np.abs(np.diff(command)))) - max_step
        if excess > 1e-12:
            return 1.0 + excess / max_step
        evaluation = initial if command == knots else model.evaluate(command)
        if not evaluation.convergence_guard_passed:
            return 1.0
        metrics = evaluation.design
        if (metrics.fidelity, -metrics.crosstalk) > (best.design.fidelity, -best.design.crosstalk):
            best_knots, best = command, evaluation
        # Keep a phase gradient even where the calibrated layer response saturates.
        gated = max(map(abs, evaluation.conditional_phase_errors_rad), default=0.0)
        spectator = max(map(abs, evaluation.spectator_phases_rad), default=0.0)
        phase_excess = max(0.0, (gated + spectator) / GAMMA_STATIC + K_NOISE - 1)
        return -metrics.fidelity + 0.01 * phase_excess

    minimize(
        objective,
        start,
        method="Nelder-Mead",
        bounds=[(-PHI_CAP, PHI_CAP)] * len(start),
        options={"initial_simplex": simplex, "maxfev": budget + 1, "xatol": 1e-6, "fatol": 1e-8},
    )
    return best_knots, best
