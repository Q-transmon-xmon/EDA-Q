"""Parallel CZ numerical kernel adapted from the EDA-Q team m1_capmatrix reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

from . import _params as pp

T_GATE = pp.CZ_GATE_TIME_NS  # 110 ns

PHI_CAP = 0.05  # Phi0, assumed flux-excursion cap
