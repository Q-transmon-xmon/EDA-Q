"""Parallel CZ numerical kernel adapted from the EDA-Q team params reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

XEB_1Q_ERR = 0.0031  # 1Q XEB error, mean 0.31% (median 0.24%)

CZ_GATE_TIME_NS = 110.0  # fixed all-microwave coupler CZ gate time
