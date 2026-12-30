"""Parallel CZ numerical kernel adapted from the EDA-Q team m3d_flux_xtalk reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import numpy as np

D_MIN = 0.5  # lattice units, qubit to its own adjacent coupler


def mutual_matrix(D, eps, p, d_min=D_MIN):
    """M_ij = eps * (d_min/d_ij)^p for i != j, M_ii = 0.  Symmetric (reciprocity of
    mutual inductance), which is the one structural assumption the model does make."""
    n = D.shape[0]
    M = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i == j or D[i, j] <= 0:
                continue
            M[i, j] = eps * (d_min / D[i, j]) ** p
    return M


def gamma_rad(zeta_mhz_integral_mhz_ns):
    """zeta integrated over the gate in MHz*ns -> conditional phase in rad."""
    return float(zeta_mhz_integral_mhz_ns * 2.0 * np.pi * 1e-3)
