"""Parallel CZ numerical kernel adapted from the EDA-Q team surrogate reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import itertools
from typing import Any

import numpy as np

from . import _params as pp

PAIRS = ((0, 1), (0, 2), (1, 2))  # gate pairs (A,B), (A,C), (B,C)

N_QUBIT = 6

P_1Q = 2.0 * (4.0 * (1.0 - pp.XEB_1Q_ERR) - 1.0) / 3.0 - 1.0

Q_TWIRL = (1.0 + P_1Q) / 2.0

_W = np.array(list(itertools.product((0, 1), repeat=6)), dtype=np.int64)  # (64,6)

_ABS = _W.sum(axis=1)

_NJ = _W[:, 1::2].sum(axis=1)  # Y-count factor

_X = (_W[:, 0] << 0) | (_W[:, 2] << 1) | (_W[:, 4] << 2)  # bitmask of i_k support

_TOUCH = np.stack([_W[:, 2 * k] | _W[:, 2 * k + 1] for k in range(3)], axis=1).astype(bool)

_POW3 = 3.0**_ABS

_PRE = 3.0 ** (_NJ - _ABS)  # lambda_w prefactor 3^{-(|w|-n_j)}

_SUBSETS = {
    "g0": (0, 1),
    "g1": (2, 3),
    "g2": (4, 5),
    "g01": (0, 1, 2, 3),
    "g02": (0, 1, 4, 5),
    "g12": (2, 3, 4, 5),
    "all": (0, 1, 2, 3, 4, 5),
}


def _support_mask(qubits):
    """w in {0,1}^6 with supp(w) subset of `qubits` (Methods Eq. 12 restriction)."""
    out = [q for q in range(6) if q not in list(qubits)]
    return np.ones(len(_W), dtype=bool) if not out else ~np.any(_W[:, out] == 1, axis=1)


_MASK = {k: _support_mask(v) for k, v in _SUBSETS.items()}

_NORM = {k: 4.0 ** (-len(v)) for k, v in _SUBSETS.items()}

_A_BITS = np.arange(8)

_Z0 = 1.0 - 2.0 * ((_A_BITS >> 0) & 1)

_Z1 = 1.0 - 2.0 * ((_A_BITS >> 1) & 1)

_Z2 = 1.0 - 2.0 * ((_A_BITS >> 2) & 1)

_POP = np.array([bin(i).count("1") for i in range(8)], dtype=float)


def _fwht8(a):
    a = np.array(a, copy=True)
    for b in (1, 2, 4):
        v = a.reshape(-1, 2, b)
        x = v[:, 0, :].copy()
        v[:, 0, :] += v[:, 1, :]
        v[:, 1, :] = x - v[:, 1, :]
        a = v.reshape(-1)
    return a


def _sos8(a):
    h = np.array(a, copy=True)
    for b in (1, 2, 4):
        v = h.reshape(-1, 2, b)
        v[:, 1, :] += v[:, 0, :]
        h = v.reshape(-1)
    return h


def H_vector(g01, g02, g12):
    """H[x] of Methods Eq. (2) for three mutually (possibly zero) coupled gates."""
    phi = g01 * (_Z0 * _Z1) + g02 * (_Z0 * _Z2) + g12 * (_Z1 * _Z2)
    zh = _fwht8(np.exp(1j * phi)) / (2.0**1.5)
    ahat = _fwht8(np.abs(zh) ** 2) / 8.0
    return _sos8((2.0**_POP) * ahat)


def twirl_p(eps):
    """Pauli twirl of diag(1,1,1,e^{i eps}): p = (|tr W|^2-1)/15 = 1-0.8 sin^2(eps/2)."""
    return 1.0 - 0.8 * np.sin(np.asarray(eps, float) / 2.0) ** 2


def cab_interleaved(F_dress, F_twirl, n):
    """Methods Eq. (3)."""
    dn = 4.0**n
    return ((dn * F_dress - 1.0) / (dn * F_twirl - 1.0)) * (1.0 - 1.0 / dn) + 1.0 / dn


DEFAULTS = dict(
    # conditional-phase sweet spots (rad), in the units of the flux/drive trims
    eps0=(0.55, -0.45, 0.85),
    KF=1.0,
    KE=1.0,
    # flux-/drive-line crosstalk from the other gates of the same layer, and the
    # small antisymmetric leak that makes all 12 parameters matter
    c_ph=0.15,
    c_th=0.15,
    g_ph=0.10,
    g_th=0.10,
    # residual ZZ at the sweet spot (gamma ~ 0.1 <=> g ~ 0.9 MHz over 110 ns,
    # i.e. the paper's "for two coupled qubits gamma_kl can be of order 0.1")
    gamma0=(0.090, 0.085, 0.080),
    gscale=1.0,
    B_u=0.030,
    B_w=0.030,
    # frustrated sweet spots:  DU_AB - DU_AC + DU_BC = 1.1 != 0
    #                          DW_AB - DW_AC + DW_BC = -1.7 != 0
    DU=(1.80, -1.20, -1.90),
    DW=(-1.00, 1.30, 0.60),
    p_floor=(0.9970, 0.9965, 0.9975),
    # feasible region: frequency-collision avoidance + coupler linear range
    box=(0.55, 0.55),
    penalty=20.0,
)


class SurrogateDevice:
    """12 calibration parameters -> exact (p, gamma) -> exact fidelities."""

    def __init__(self, q_twirl=Q_TWIRL, **kw):
        cfg: dict[str, Any] = dict(DEFAULTS)
        cfg.update(kw)
        self.cfg = cfg
        self.eps0 = np.asarray(cfg["eps0"], float)
        self.KF, self.KE = float(cfg["KF"]), float(cfg["KE"])
        self.c_ph, self.c_th = float(cfg["c_ph"]), float(cfg["c_th"])
        self.g_ph, self.g_th = float(cfg["g_ph"]), float(cfg["g_th"])
        self.gamma0 = np.asarray(cfg["gamma0"], float)  # (AB, AC, BC)
        self.gscale = float(cfg["gscale"])
        self.B_u, self.B_w = float(cfg["B_u"]), float(cfg["B_w"])
        self.DU = np.asarray(cfg["DU"], float)
        self.DW = np.asarray(cfg["DW"], float)
        self.p_floor = np.asarray(cfg["p_floor"], float)
        self.box = np.asarray(cfg["box"], float)  # (TH_MAX, PH_MAX)
        self.penalty = float(cfg["penalty"])
        self.q = float(q_twirl)
        self._qw = (3.0 * self.q) ** _ABS
        self._Ftw = {
            "all": ((1.0 + 3.0 * self.q) / 4.0) ** 6,
            "g0": ((1.0 + 3.0 * self.q) / 4.0) ** 2,
            "g1": ((1.0 + 3.0 * self.q) / 4.0) ** 2,
            "g2": ((1.0 + 3.0 * self.q) / 4.0) ** 2,
            "g01": ((1.0 + 3.0 * self.q) / 4.0) ** 4,
            "g02": ((1.0 + 3.0 * self.q) / 4.0) ** 4,
            "g12": ((1.0 + 3.0 * self.q) / 4.0) ** 4,
        }

    # ------------------------------------------------------------------ model
    def clip(self, x):
        x = np.asarray(x, float).reshape(-1)
        lim = np.concatenate([np.full(N_QUBIT, self.box[0]), np.full(N_QUBIT, self.box[1])])
        return np.clip(x, -lim, lim)

    def violation(self, x):
        c = self.clip(x)
        return float(np.sum((np.asarray(x, float).reshape(-1) - c) ** 2))

    def uw(self, x):
        """Effective coupler-flux (u) and drive (w) level of the three gates."""
        x = self.clip(x)
        th, ph = x[:N_QUBIT], x[N_QUBIT:]
        s_th, d_th = th[0::2] + th[1::2], th[0::2] - th[1::2]
        s_ph, d_ph = ph[0::2] + ph[1::2], ph[0::2] - ph[1::2]
        u = (1.0 - self.c_ph) * s_ph + self.c_ph * s_ph.sum() + self.g_ph * d_ph
        w = (1.0 - self.c_th) * s_th + self.c_th * s_th.sum() + self.g_th * d_th
        return u, w

    def eps(self, x):
        u, w = self.uw(x)
        return self.KF * u + self.KE * w - self.eps0

    def gamma_p(self, x):
        """(gamma matrix (3,3), depolarizing parameters p (3,))."""
        u, w = self.uw(x)
        eps = self.KF * u + self.KE * w - self.eps0
        p = np.clip(self.p_floor * twirl_p(eps), 1e-6, 1.0)
        gv = self.gscale * (
            self.gamma0
            + self.B_u * (u[np.array([0, 0, 1])] - u[np.array([1, 2, 2])] - self.DU) ** 2
            + self.B_w * (w[np.array([0, 0, 1])] - w[np.array([1, 2, 2])] - self.DW) ** 2
        )
        g = np.zeros((3, 3))
        g[0, 1] = g[1, 0] = gv[0]
        g[0, 2] = g[2, 0] = gv[1]
        g[1, 2] = g[2, 1] = gv[2]
        return g, p

    # -------------------------------------------------------------- fidelities
    def twirl_fidelity(self, nq):
        """F of the twirling gate itself (CAB with the identity target)."""
        return ((1.0 + 3.0 * self.q) / 4.0) ** nq

    def lambdas(self, x):
        """All 64 quality parameters lambda_w (Methods Eq. 2) for parameters x."""
        g, p = self.gamma_p(x)
        H = H_vector(g[0, 1], g[0, 2], g[1, 2])
        c = np.ones(len(_W))
        for k in range(3):
            c[_TOUCH[:, k]] *= p[k]
        return c * H[_X] * _PRE, g, p

    def _fid(self, lam, key, weight):
        m = _MASK[key]
        return float(_NORM[key] * np.sum(weight[m] * lam[m]))

    def evaluate(self, x):
        """All pure + dressed fidelities and all correlations for parameters x."""
        lam, g, p = self.lambdas(x)
        F = {k: self._fid(lam, k, _POW3) for k in _SUBSETS}
        Fd = {k: self._fid(lam, k, self._qw) for k in _SUBSETS}
        out = dict(gamma=g, p=p, eps=self.eps(x), lam=lam)
        out["F1"] = np.array([F["g0"], F["g1"], F["g2"]])
        out["F12"] = np.array([F["g01"], F["g02"], F["g12"]])
        out["F123"] = F["all"]
        out["Fd1"] = np.array([Fd["g0"], Fd["g1"], Fd["g2"]])
        out["Fd12"] = np.array([Fd["g01"], Fd["g02"], Fd["g12"]])
        out["Fd123"] = Fd["all"]
        out["C1"] = _corr(out["F12"], out["F1"])
        out["C123"] = _corr1(out["F123"], out["F1"])
        out["Cd1"] = _corr(out["Fd12"], out["Fd1"])
        out["Cd123"] = _corr1(out["Fd123"], out["Fd1"])
        out["sum_g2"] = float(g[0, 1] ** 2 + g[0, 2] ** 2 + g[1, 2] ** 2)
        out["Ftwirl6"] = self._Ftw["all"]
        out["Ftwirl2"] = self._Ftw["g0"]
        out["pure_from_dressed"] = cab_interleaved(out["Fd123"], out["Ftwirl6"], 6)
        return out

    # -------------------------------------------------------------- objectives
    # Nelder-Mead *minimises*, so the target functions are the negated
    # fidelities plus a quadratic penalty for leaving the feasible box.
    def obj_global(self, x):
        return -self.evaluate(x)["Fd123"] + self.penalty * self.violation(x)

    def obj_local(self, x):
        return -float(np.mean(self.evaluate(x)["Fd1"])) + self.penalty * self.violation(x)


def _corr1(Fg, Fk):
    pr = float(np.prod(Fk))
    return (Fg - pr) / np.sqrt(Fg * pr)


def _corr(F12, F1):
    out = np.zeros(3)
    for n, (k, other) in enumerate(PAIRS):
        pr = F1[k] * F1[other]
        out[n] = (F12[n] - pr) / np.sqrt(F12[n] * pr)
    return out


def start_point(dev):
    """Post 'fast + parallel calibration' starting point of Fig. 4.

    Methods: "Before this optimization experiment, each local CZ gate was
    calibrated with the fast calibration and parallel calibration approaches."
    Each gate is therefore calibrated *in isolation* -- its own conditional
    phase is nulled with the coupler flux trim at its nominal value (phi = 0)
    and the whole compensation carried by the drive trim -- and the resulting
    parameters are then run *in parallel*, where the flux/drive-line crosstalk
    c_ph, c_th from the other two gates of the layer re-introduces a conditional
    phase error.  Ignoring inter-gate ZZ is exactly what the paper's starting
    point does.
    """
    s_ph = np.zeros(3)  # nominal coupler flux
    s_th = (dev.eps0 - dev.KF * s_ph) / dev.KE  # isolated eps_k = 0
    th = np.zeros(N_QUBIT)
    th[0::2] = s_th / 2.0
    th[1::2] = s_th / 2.0
    return dev.clip(np.concatenate([th, np.zeros(N_QUBIT)]))
