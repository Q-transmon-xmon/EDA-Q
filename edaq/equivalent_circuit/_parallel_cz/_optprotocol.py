"""Parallel CZ numerical kernel adapted from the EDA-Q team optprotocol reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

from typing import Any

import numpy as np
from scipy.optimize import minimize

from . import _surrogate as sg

METRIC_WINDOW = (100, 180)  # paper: "data from iterations 100-180"

MAXFEV = 200

SIMPLEX_STEP = 0.15


def _corr(Fg, Fk):
    Fg = max(float(Fg), 1e-9)
    pr = max(float(np.prod(Fk)), 1e-12)
    return (Fg - pr) / np.sqrt(Fg * pr)


class NoisyObjective:
    """Target function = (iterative fidelity) - (reference fidelity), measured."""

    #: quantities re-measured for both the iterative and the reference parameters
    KEYS = ("Fd123", "Fd1", "Fd12")

    def __init__(
        self, dev, kind="global", sigma=3.17e-3, drift_amp=2.0e-3, drift_tau=60.0, seed=0, alpha=0.0
    ):
        assert kind in ("global", "local")
        self.dev = dev
        self.kind = kind
        self.sigma = float(sigma)
        self.drift_amp = float(drift_amp)
        self.rho = float(np.exp(-1.0 / drift_tau))
        self.alpha = float(alpha)  # explicit inter-gate-correlation penalty
        self.rng = np.random.default_rng(seed)
        self.trace = []
        self.x_ref = None
        self._d = 0.0

    # ---------------------------------------------------------------- measured
    def _drift(self):
        s = np.sqrt(max(0.0, 1.0 - self.rho**2)) * self.drift_amp
        self._d = self.rho * self._d + s * self.rng.standard_normal()
        return self._d

    def reset(self, x0):
        self.x_ref = np.array(x0, float).copy()
        self.ref_true = {
            k: np.atleast_1d(np.asarray(self.dev.evaluate(self.x_ref)[k], float)) for k in self.KEYS
        }
        self.trace = []
        self._d = 0.0
        return self

    # ------------------------------------------------------------------ target
    def __call__(self, x):
        d = self._drift()
        o_it = self.dev.evaluate(x)
        it = {
            k: np.atleast_1d(np.asarray(o_it[k], float))
            + d
            + self.sigma * self.rng.standard_normal(np.shape(o_it[k]))
            for k in self.KEYS
        }
        rf = {
            k: self.ref_true[k] + d + self.sigma * self.rng.standard_normal(self.ref_true[k].shape)
            for k in self.KEYS
        }
        c_it = _corr(it["Fd123"][0], it["Fd1"])
        if self.kind == "global":
            target = float(it["Fd123"][0] - rf["Fd123"][0])
        else:
            target = float(np.mean(it["Fd1"] - rf["Fd1"]))
        target -= self.alpha * c_it  # correlation-aware target function
        rec = dict(
            x=np.array(x, float),
            target=target,
            F_it=float(it["Fd123"][0]),
            F_rf=float(rf["Fd123"][0]),
            C_it=c_it,
            C_rf=_corr(rf["Fd123"][0], rf["Fd1"]),
            Cp_it=np.array(
                [
                    _corr(it["Fd12"][n], [it["Fd1"][sg.PAIRS[n][0]], it["Fd1"][sg.PAIRS[n][1]]])
                    for n in range(3)
                ]
            ),
            Cp_rf=np.array(
                [
                    _corr(rf["Fd12"][n], [rf["Fd1"][sg.PAIRS[n][0]], rf["Fd1"][sg.PAIRS[n][1]]])
                    for n in range(3)
                ]
            ),
        )
        for k in ("Fd123", "Cd123", "F123", "C123", "sum_g2", "C1", "Cd1"):
            rec[k] = o_it[k]
        rec["p"] = o_it["p"]
        self.trace.append(rec)
        return -target


def run(
    dev,
    kind="global",
    seed=0,
    maxfev=MAXFEV,
    sigma=3.17e-3,
    drift_amp=2.0e-3,
    step=SIMPLEX_STEP,
    x0=None,
    alpha=0.0,
):
    """One full Nelder-Mead optimisation run; returns (result, trace)."""
    obj = NoisyObjective(
        dev, kind=kind, sigma=sigma, drift_amp=drift_amp, seed=seed, alpha=alpha
    ).reset(sg.start_point(dev) if x0 is None else x0)
    rng = np.random.default_rng(1000 + seed)
    x0 = obj.x_ref
    simp = np.vstack(
        [x0] + [x0 + step * (np.eye(12)[i] + 0.1 * rng.standard_normal(12)) for i in range(12)]
    )
    res = minimize(
        obj,
        x0,
        method="Nelder-Mead",
        options=dict(maxfev=maxfev, xatol=1e-4, fatol=1e-11, initial_simplex=simp),
    )
    return res, obj.trace


def window_stats(trace, lo=METRIC_WINDOW[0], hi=METRIC_WINDOW[1]):
    """Mean / SE of the Fig. 4 metrics over iterations [lo, hi)."""
    sub = trace[lo:hi] or trace
    out: dict[str, Any] = {"n": len(sub)}
    for key in ("Fd123", "Cd123", "F123", "C123", "sum_g2", "F_it", "F_rf", "C_it", "C_rf"):
        v = np.array([float(s[key]) for s in sub])
        out[key] = (float(v.mean()), float(v.std(ddof=1) / np.sqrt(len(v))))
    for key in ("Cd1", "C1", "Cp_it", "Cp_rf", "p"):
        v = np.array([np.asarray(s[key], float) for s in sub])
        out[key] = (v.mean(axis=0), v.std(axis=0, ddof=1) / np.sqrt(len(v)))
    return out


def endpoint(trace, lo=METRIC_WINDOW[0], hi=METRIC_WINDOW[1]):
    """The four numbers quoted in the paper for one run (exact device metrics)."""
    s = window_stats(trace, lo, hi)
    return dict(
        F=s["Fd123"][0],
        C=s["Cd123"][0],
        sum_g2=s["sum_g2"][0],
        prod_p=float(np.prod(s["p"][0])),
        mean_p=float(np.mean(s["p"][0])),
        F_se=s["Fd123"][1],
        C_se=s["Cd123"][1],
        F_meas=s["F_it"][0],
        C_meas=s["C_it"][0],
    )
