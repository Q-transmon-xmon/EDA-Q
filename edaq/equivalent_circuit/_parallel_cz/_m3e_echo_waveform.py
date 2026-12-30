"""Parallel CZ numerical kernel adapted from the EDA-Q team m3e_echo_waveform reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import numpy as np
import scipy.sparse.linalg as spla

from . import _m1_capmatrix as m1
from . import _m2_exact_ham as m2
from . import _m3d_flux_xtalk as m3d

T_NS = m1.T_GATE  # 110 ns

PHI_CAP = m1.PHI_CAP  # 0.05 Phi0

UU = 2.0 * np.pi * 1e-3  # rad per (MHz * ns)

SLEW_MAX = 0.05 / 5.0  # Phi0 per ns, ASSUMED flux-line slew rate (see D)

BITS = ["00", "01", "10", "11"]

IDX_BIT = {"00": (0, 0), "01": (0, 1), "10": (1, 0), "11": (1, 1)}


def wrap(a):
    """principal value in (-pi, pi]; a conditional phase is only defined mod 2 pi."""
    return float((np.asarray(a, float) + np.pi) % (2.0 * np.pi) - np.pi)


def f_avg(uc, ref):
    """the SAME convention as c2_flux_noise_echo.f_avg, so the M3-E numbers are
    formally comparable with C4/C5: process fidelity normalised by both norms, then
    F_avg = (4 F_pro + 1) / 5.  Norm-normalisation means leakage does NOT enter
    F_avg, so leakage is always reported next to it."""
    nr = float(np.trace(ref.conj().T @ ref).real)
    nu = float(np.trace(uc.conj().T @ uc).real)
    f_pro = float(abs(np.trace(ref.conj().T @ uc)) ** 2) / max(nr * nu, 1e-30)
    return (4.0 * min(f_pro, 1.0) + 1.0) / 5.0, f_pro


class CellProp:
    """exact time-ordered propagator of the 3-node circuit cell, in a projected
    interaction picture.

    H(t) = A0 + h(t) B is EXACT, not an approximation: A0 holds the charging
    energy, both qubit Josephson terms and nothing else, B = -cos(phi_c_hat) is a
    fixed sparse operator, and h(t) = E_J,c^max |cos(pi (phi_c,idle + s(t)))| is
    the only time-dependent scalar.  The projection onto the K lowest eigenstates
    of the idle Hamiltonian and the rotating-wave cutoff on the interaction-picture
    couplings are the two approximations, and both are convergence-tested.
    """

    def __init__(self, ec, ejmax, phi_idle, nmax=6, K=20, omega_cut=2000.0, n_slices=800):
        self.ec = np.asarray(ec, float)
        self.ejmax = np.asarray(ejmax, float)
        self.phi_idle = [float(x) for x in phi_idle]
        self.nmax, self.K = int(nmax), int(K)
        self.omega_cut, self.n_slices = float(omega_cut), int(n_slices)
        S = 2 * nmax + 1
        self.S = S
        ejq = m2.ej_of_phi(self.ejmax, self.phi_idle)
        Hc = m2.build_H(self.ec, np.zeros(3), nmax).tocsr()
        c0 = m2.cos_phi_op(0, nmax, 3).tocsr()
        c1 = m2.cos_phi_op(1, nmax, 3).tocsr()
        c2 = m2.cos_phi_op(2, nmax, 3).tocsr()
        self.A0 = (Hc - float(ejq[0]) * c0 - float(ejq[2]) * c2).tocsr()
        self.Bop = (-c1).tocsr()
        self.h_idle = float(self.ejmax[1] * abs(np.cos(np.pi * self.phi_idle[1])))
        H_idle = (self.A0 + self.h_idle * self.Bop).tocsr()
        val, vec = spla.eigsh(
            H_idle, k=min(K, H_idle.shape[0] - 2), which="SA", tol=0.0, maxiter=200000
        )
        o = np.argsort(val)
        self.eps_full = val[o]
        W = vec[:, o]
        self.W = W
        self.AK = W.conj().T @ (self.A0 @ W)
        self.BK = W.conj().T @ (self.Bop @ W)
        HK = self.AK + self.h_idle * self.BK
        HK = 0.5 * (HK + HK.conj().T)
        e0, V0 = np.linalg.eigh(HK)
        self.e0, self.V0 = e0, V0
        self.G = V0.conj().T @ self.BK @ V0  # K x K, Hermitian
        self.G = 0.5 * (self.G + self.G.conj().T)
        dE = e0[:, None] - e0[None, :]
        self.dE = dE
        self.mask = np.abs(dE) <= self.omega_cut
        np.fill_diagonal(self.mask, True)
        # the computational basis is the product of the three ISLAND eigenstates at
        # the idle bias, exactly as m2.product_basis builds it - NOT a single charge
        # state.  A transmon eigenstate is a superposition of many |n>, so taking one
        # charge index here loses ~91% of the state and silently destroys every
        # metric downstream.
        us = []
        for i in range(3):
            Hi = m2.build_H([[float(self.ec[i, i])]], [float(ejq[i])], nmax).toarray()
            _, vi = np.linalg.eigh(Hi)
            us.append(vi)
        cols = []
        for b in BITS:
            na, nb = IDX_BIT[b]
            cols.append(np.kron(np.kron(us[0][:, na], us[1][:, 0]), us[2][:, nb]))
        self.Pfull = np.array(cols).T  # dim x 4
        self.P4 = W.conj().T @ self.Pfull  # K x 4, bare -> subspace
        self.bare_weight = [float(np.linalg.norm(self.P4[:, j]) ** 2) for j in range(4)]
        self.idx4 = [None] * 4

    def h_of_s(self, s):
        return float(self.ejmax[1] * abs(np.cos(np.pi * (self.phi_idle[1] + s))))

    def propagate(self, s_of_t, t_total=T_NS, n_slices=None):
        """s_of_t(t) in Phi0; returns the 4x4 computational block U_Q, the K x K
        subspace propagator, and diagnostics."""
        n = int(n_slices or self.n_slices)
        dt = t_total / n
        Up = np.eye(self.K, dtype=complex)
        Gm, msk, dE = self.G, self.mask, self.dE
        for m in range(n):
            tm = (m + 0.5) * dt
            dh = self.h_of_s(float(s_of_t(tm))) - self.h_idle
            if abs(dh) < 1e-14:
                continue
            D = (dh * Gm) * np.exp(1j * UU * dE * tm) * msk
            D = 0.5 * (D + D.conj().T)
            w, v = np.linalg.eigh(D)
            Us = (v * np.exp(-1j * UU * w * dt)) @ v.conj().T
            Up = Us @ Up
        ph0 = np.exp(-1j * UU * self.e0 * t_total)
        UK = self.V0 @ (ph0[:, None] * Up) @ self.V0.conj().T
        UQ = self.P4.conj().T @ UK @ self.P4
        return UQ, UK

    def metrics(self, UQ):
        """conditional phase, leakage, and the average gate fidelity against the
        ideal CZ with every single-qubit Z frame calibrated out."""
        d = np.diag(UQ)
        th = {b: float(np.angle(d[k])) for k, b in enumerate(BITS)}
        cond = wrap(th["00"] - th["01"] - th["10"] + th["11"])
        # the optimal single-qubit Z frame, exactly: subtract (theta_00, theta_01,
        # theta_10, theta_01 + theta_10 - theta_00), which is Z_a (x) Z_b up to a
        # global phase and leaves ONLY the conditional phase on |11>.
        psi = np.array([th["00"], th["01"], th["10"], th["01"] + th["10"] - th["00"]])
        Zc = np.diag(np.exp(1j * psi))
        UZ = Zc.conj().T @ UQ
        ideal = np.diag([1.0, 1.0, 1.0, -1.0]).astype(complex)
        f, fpro = f_avg(UZ, ideal)
        P = np.abs(UQ) ** 2
        leak = float(1.0 - P.sum(axis=0).mean())
        swap = float(P[1, 2] + P[2, 1])
        ret = float(min(abs(x) for x in d))
        return dict(
            theta=th,
            cond=cond,
            cond_err=wrap(cond - np.pi),
            infid=float(1.0 - f),
            f_avg=float(f),
            f_pro=fpro,
            leak=leak,
            swap=swap,
            ret_min=ret,
            leak_excess=leak,
            zframe=[float(x) for x in psi],
        )


TRAPZ = getattr(np, "trapezoid", None) or np.trapz  # numpy >= 2.0

NMAX_S, NMAX_V = 8, 9  # charge half-width: search / verification

K_SUB = 40  # idle eigenstates kept (K = 32 already good to 2e-4 rad)

WCUT = 2000.0  # MHz, interaction-picture rotating-wave cutoff (>= 1600)

N_S, N_V = 660, 1320  # Richardson base slice counts: search / verification


GAMMA_STATIC = 0.1487278163139713  # rad, INHERITED from c3/c4/c5 (= |zeta_B| T)

K_NOISE = 0.0043  # INHERITED: C4's layer-cell quasi-static flux-noise floor


def prop_rich(cp, s_of_t, n=None, guard=1.0):
    """Richardson-extrapolated propagation.  The slice error of the midpoint
    time-ordered product is O(dt^2) and cleanly geometric (measured ratio 4.0 per
    halving in section A), so (4 f(2N) - f(N)) / 3 removes it: at N = 1320 the
    extrapolated conditional phase agrees with the N -> inf limit to 1.2e-4 rad,
    i.e. 0.6 % of the 0.02 rad layer budget, for 3x the cost of one N run.
    The extrapolation is only meaningful while cond(N) and cond(2N) sit on the
    same 2 pi branch; if they differ by more than `guard` rad the raw 2N value is
    returned and `branch_safe` is set False so a bad waveform can never be
    rewarded for a wrap-around."""
    n = int(n or N_S)
    U1, _ = cp.propagate(s_of_t, n_slices=n)
    U2, _ = cp.propagate(s_of_t, n_slices=2 * n)
    m1, m2 = cp.metrics(U1), cp.metrics(U2)
    safe = abs(m2["cond"] - m1["cond"]) <= guard
    w = (4.0 / 3.0, -1.0 / 3.0) if safe else (1.0, 0.0)
    out = {
        k: w[0] * m2[k] + w[1] * m1[k]
        for k in ("cond", "leak", "f_avg", "f_pro", "swap", "ret_min")
    }
    out["cond_err"] = wrap(out["cond"] - np.pi)
    out["branch_safe"] = bool(safe)
    out["rich_gap_rad"] = abs(m2["cond"] - m1["cond"])
    out["theta"] = m2["theta"]
    return out, U2


def xtalk_tensors(inh, eps, p):
    """M3-D's dynamic transfer at crosstalk corner (eps, p), rebuilt here from the
    stored exact cell Jacobian/Hessian so that M3-E and M3-D cannot drift apart.

    Returns
      Cv[i]  : the flux actually landing on line i when the three driven lines are
               commanded with the SAME unit waveform (so the commanded amplitude of
               driven bond k is multiplied by Cv[NQ+k]).
      g1[k]  : d zeta_k / d (flux on the three cell nodes), contracted with Cv, for
               spectator bond k -> the term linear in the net flux AREA I1.
      g2[k]  : the same contracted with the cell Hessian -> the term quadratic in
               the amplitude, proportional to I2 = int a^2 dt.  This is the piece a
               sign-reversed echo CANNOT cancel, and M3-D showed it is second order.
    """
    NQ, NC = inh["NQ"], inh["NC"]
    M = m3d.mutual_matrix(inh["D"], eps, p)
    A = np.eye(NQ + NC) + M
    Cv = A[:, inh["DRIVEN_NODES"]].sum(axis=1)
    J, H = inh["J"], inh["H"]
    Hz = H[2]
    g1, g2 = {}, {}
    for k in inh["SPEC"]:
        aa, bb, cn = inh["BN"][k]
        v = np.array([Cv[aa], Cv[cn], Cv[bb]], float)
        g1[k] = float(J[2] @ v)
        g2[k] = float(0.5 * v @ Hz @ v)
    delta = {k: float(Cv[NQ + k] - 1.0) for k in inh["DRIVEN"]}
    return Cv, g1, g2, delta


def gamma_spec(g1, g2, I1, I2, spec):
    """spectator-bond correlated phase in rad, M3-D's gamma_rad convention."""
    return {k: m3d.gamma_rad(g1[k] * I1 + g2[k] * I2) for k in spec}
