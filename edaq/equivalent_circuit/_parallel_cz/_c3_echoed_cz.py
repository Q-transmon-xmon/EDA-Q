"""Parallel CZ numerical kernel adapted from the EDA-Q team c3_echoed_cz reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import numpy as np

from . import _optprotocol as op
from . import _r5_optimization as r5
from . import _surrogate as sg


def surrogate_point(kappa, dleak, cfg, ff=False):
    """inject the re-designed gate into the calibrated 6-qubit surrogate:
    kappa scales the inter-gate ZZ (gamma0, B_u, B_w) exactly as r7/r8 did, and
    dleak is an extra incoherent per-gate error on top of the calibrated
    p_floor (leakage + noise-induced conditional-phase spread)."""
    c = dict(cfg)
    kv = np.clip(np.atleast_1d(np.asarray(kappa, float)), 0.0, 1.0)
    if kv.size == 1:
        kv = np.repeat(kv, len(c["gamma0"]))
    c["gamma0"] = tuple(float(k * g) for k, g in zip(kv, c["gamma0"], strict=True))
    kb = float(np.mean(kv))  # the parameter-dependent part is a scalar
    c["B_u"] = kb * c["B_u"]
    c["B_w"] = kb * c["B_w"]
    c["p_floor"] = tuple(float(max(1.0 - dleak, 1e-6) * p) for p in c["p_floor"])
    if ff:
        c.update(c_ph=0.0, c_th=0.0, g_ph=0.0, g_th=0.0)
    return sg.SurrogateDevice(**c)


def protocol_stats(dev, seeds):
    """the paper's own measurement protocol: Nelder-Mead, maxfev = 200, CAB
    shot noise + drift, metrics from iterations 100-180, global objective."""
    eps = [
        op.endpoint(op.run(dev, kind="global", seed=s, sigma=r5.SIGMA, drift_amp=r5.DRIFT_AMP)[1])
        for s in seeds
    ]
    return (
        float(np.median([e["F"] for e in eps])),
        float(np.median([e["C"] for e in eps])),
        float(np.median([e["mean_p"] for e in eps])),
    )
