"""Calibrated six-qubit parallel CZ layer and its driven-cell dynamics."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from math import isfinite, log, sqrt
from pathlib import Path

import numpy as np

from edaq.interfaces.analysis import BackendUnavailable


@dataclass(frozen=True)
class ParallelCZMetrics:
    """Dimensionless inter-gate phase factor, excess leakage and layer metrics."""

    kappa: float
    excess_leakage: float
    fidelity: float
    crosstalk: float


@dataclass(frozen=True)
class ParallelCZEvaluation:
    """Predicted layer metrics under the calibrated static-trim assumption."""

    design: ParallelCZMetrics
    conditional_phase_errors_rad: tuple[float, ...]
    spectator_phases_rad: tuple[float, ...]
    convergence_guard_passed: bool
    with_noise: ParallelCZMetrics | None = None
    decoherence_kappa: float | None = None
    drift_kappa: float | None = None


class ParallelCZModel:
    """Reference 2×3 patch with three simultaneous 110 ns CZ pulses.

    Each input is one piecewise-linear flux command shared across the three
    drive lines. Cell propagation and the calibrated six-qubit layer
    surrogate model different scales of the experiment.
    """

    def __init__(self):
        try:
            from ._parallel_cz import _c3_echoed_cz, _m3e_echo_waveform, _r5_optimization
        except ImportError as exc:
            raise BackendUnavailable("Install edaq[simulation] for parallel CZ") from exc

        self._surrogate = _c3_echoed_cz
        self._closed = _m3e_echo_waveform
        _, self._config = _r5_optimization.calibrated_device()
        asset = Path(__file__).with_name("_parallel_cz") / "reference.json"
        reference = json.loads(asset.read_text(encoding="utf-8"))
        self._calibration = reference["calibration"]
        for name in ("ec", "ejmax", "phi", "D", "J", "H"):
            self._calibration[name] = np.asarray(self._calibration[name])
        self._waveforms = {name: tuple(knots) for name, knots in reference["waveforms"].items()}
        self._sigma_t2 = reference["sigma_t2"]
        data = self._calibration
        transfer, self._linear, self._quadratic, _ = self._closed.xtalk_tensors(data, 0.01, 3)
        self._transfer = tuple(float(transfer[data["NQ"] + k]) for k in data["DRIVEN"])

    @property
    def reference_waveforms(self) -> dict[str, tuple[float, ...]]:
        """Starting commands on uniform time knots, including the fine waveforms."""
        return self._waveforms.copy()

    @cached_property
    def baseline(self) -> ParallelCZMetrics:
        """Evaluate the calibrated unsuppressed layer using the same CAB protocol."""
        return self._layer_metrics(1.0, 0.0)

    def _layer_metrics(self, kappa: float, leakage: float) -> ParallelCZMetrics:
        device = self._surrogate.surrogate_point(kappa, leakage, self._config)
        seeds = [9301 + 13 * index for index in range(6)]
        fidelity, crosstalk, _ = self._surrogate.protocol_stats(device, seeds)
        return ParallelCZMetrics(float(kappa), float(leakage), fidelity, crosstalk)

    @cached_property
    def _propagator(self):
        kernel = self._closed
        data = self._calibration
        return kernel.CellProp(
            data["ec"],
            data["ejmax"],
            data["phi"],
            nmax=kernel.NMAX_V,
            K=kernel.K_SUB,
            omega_cut=kernel.WCUT,
            n_slices=kernel.N_V,
        )

    def _propagate(self, command):
        return self._closed.prop_rich(self._propagator, command, n=self._closed.N_V)[0]

    @cached_property
    def _idle_leakage(self):
        return self._propagate(lambda _: 0.0)["leak"]

    def evaluate(
        self,
        knots: Sequence[float],
        *,
        include_noise: bool = False,
        recalibration_s: float = 1000.0,
    ) -> ParallelCZEvaluation:
        """Propagate a flux command in Φ0, optionally including T1/T2 and drift.

        The noise band uses the calibrated T2 ensemble and the coupler flux
        derivative. Fidelity and crosstalk are predicted fractions from the
        reference calibration protocol.
        """
        kernel = self._closed
        values = np.asarray(knots, dtype=float)
        if values.ndim != 1 or values.size < 3 or not np.isfinite(values).all():
            raise ValueError("Provide at least three finite flux knots")
        if values[0] != 0 or values[-1] != 0 or np.max(np.abs(values)) > kernel.PHI_CAP + 1e-12:
            raise ValueError("Flux must start and end at zero and stay within ±0.05 Φ0")
        times = np.linspace(0.0, kernel.T_NS, values.size)
        if np.max(np.abs(np.diff(values))) / times[1] > kernel.SLEW_MAX + 1e-12:
            raise ValueError("Flux slew exceeds 0.01 Φ0/ns")
        if include_noise and (not isfinite(recalibration_s) or recalibration_s < 1e-9):
            raise ValueError("Recalibration interval must be finite and at least 1 ns")

        def command(time):
            return float(np.interp(time, times, values))

        rows = [
            self._propagate(lambda time, gain=gain: gain * command(time)) for gain in self._transfer
        ]
        phase_errors = tuple(float(row["cond_err"]) for row in rows)
        phases = kernel.gamma_spec(
            self._linear,
            self._quadratic,
            kernel.TRAPZ(values, times),
            kernel.TRAPZ(values**2, times),
            self._calibration["SPEC"],
        )
        gated = max(map(abs, phase_errors)) / kernel.GAMMA_STATIC
        spectator = max(map(abs, phases.values())) / kernel.GAMMA_STATIC
        kappa = min(1.0, gated + spectator + kernel.K_NOISE)
        leakage = max(0.0, max(row["leak"] for row in rows) - self._idle_leakage)
        design = self._layer_metrics(kappa, leakage)
        convergence = all(row["branch_safe"] for row in rows)
        base = (design, phase_errors, tuple(phases.values()), convergence)
        if not include_noise:
            return ParallelCZEvaluation(*base)
        return ParallelCZEvaluation(*base, *self._noise(command, design, recalibration_s))

    def _noise(self, command, design, recalibration_s):
        from ._parallel_cz import _m3f_mesolve as open_system

        kernel = self._closed
        data = self._calibration
        args = (data["ec"], data["ejmax"], data["phi"])
        closed = open_system.OpenCell(*args, n_slices=open_system.N_CLOSED)
        opened = open_system.OpenCell(*args, K=open_system.K_O, n_slices=open_system.N_F)
        gain = float(np.mean(self._transfer))

        def bond(time):
            return gain * command(time)

        step = 2e-4
        phases = [
            closed.metrics(closed.lam_closed(bond, n=open_system.N_CLOSED, dc=dc)[0])["cond"]
            for dc in (-step, step)
        ]
        derivative = kernel.wrap(phases[1] - phases[0]) / (2 * step)
        sigma_drift = 2e-6 * sqrt(log(1e9 * recalibration_s))
        drift = abs(derivative) * sigma_drift / kernel.GAMMA_STATIC
        noiseless = opened.metrics(opened.lam_closed(bond, n=open_system.N_CLOSED)[0])
        combined = opened.metrics(
            open_system.ensemble_lam(opened, bond, self._sigma_t2, True, open_system.N_F)
        )
        idle = closed.metrics(closed.lam_closed(lambda _: 0.0, n=open_system.N_CLOSED)[0])
        decoherence = min(1.0, abs(combined["cond_err"]) / kernel.GAMMA_STATIC) - min(
            1.0, abs(noiseless["cond_err"]) / kernel.GAMMA_STATIC
        )
        leakage = max(design.excess_leakage, combined["leak"] - idle["leak"])
        kappa = float(np.clip(design.kappa + decoherence + drift, 0, 1))
        return self._layer_metrics(kappa, leakage), float(decoherence), float(drift)
