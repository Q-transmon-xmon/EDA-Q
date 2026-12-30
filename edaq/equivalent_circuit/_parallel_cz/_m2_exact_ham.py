"""Parallel CZ numerical kernel adapted from the EDA-Q team m2_exact_ham reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import numpy as np
import scipy.sparse as sp

NMAX = 10  # charge-basis half-width per node; converged in section A


def build_H(ec, ej, nmax=NMAX):
    """sparse H [MHz] in the product charge basis |n_0, n_1, n_2>."""
    ec = np.asarray(ec, float)
    ej = np.asarray(ej, float)
    N = len(ej)
    S = 2 * nmax + 1
    dim = S**N
    w = S ** np.arange(N - 1, -1, -1)
    grid = np.indices((S,) * N).reshape(N, dim).T.astype(float) - nmax
    diag = 4.0 * np.einsum("ki,ij,kj->k", grid, ec, grid)
    idx_all = np.arange(dim)
    rows, cols, vals = [idx_all], [idx_all], [diag]
    for i in range(N):
        for sgn in (1.0, -1.0):
            nn = grid.copy()
            nn[:, i] += sgn
            ok = np.all((nn >= -nmax) & (nn <= nmax), axis=1)
            if not ok.any():
                continue
            tgt = ((nn[ok] + nmax) * w).sum(axis=1).astype(np.int64)
            rows.append(idx_all[ok])
            cols.append(tgt)
            vals.append(np.full(int(ok.sum()), -0.5 * float(ej[i])))
    return sp.coo_matrix(
        (np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(dim, dim)
    ).tocsr()


def cos_phi_op(node, nmax=NMAX, N=3):
    """cos(phat_node) as a sparse operator; build_H with E_J = 1 on that node."""
    ej = np.zeros(N)
    ej[node] = 1.0
    return -build_H(np.zeros((N, N)), ej, nmax)


def ej_of_phi(ej_max, phi):
    return np.asarray(ej_max, float) * np.abs(np.cos(np.pi * np.asarray(phi, float)))
