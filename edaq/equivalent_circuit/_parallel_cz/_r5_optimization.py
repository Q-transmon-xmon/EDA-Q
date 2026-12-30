"""Parallel CZ numerical kernel adapted from the EDA-Q team r5_optimization reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

from . import _r5_calibrate as rc
from . import _surrogate as sg

CALIB_V = dict(
    e0=0.8824420113511884,
    KF=1.0334515873956647,
    kr=0.18772603301623186,
    cs=0.44424129602237594,
    Bs=0.009888428848412003,
    du=0.5693400935252094,
    dw=0.4430491338346771,
    g0=0.08900204588805541,
    pf=0.008475345269185062,
    bx=0.6530349424327164,
    sig=0.004318514477404337,
)

SIGMA = CALIB_V["sig"]  # s.e. of one CAB fidelity measurement

DRIFT_AMP = 2.0e-3  # common OU drift, tau = 60 iterations


def calibrated_device():
    """The 6-qubit surrogate device used for the whole of Fig. 4."""
    cfg = rc.make_cfg(CALIB_V)
    return sg.SurrogateDevice(**cfg), cfg
