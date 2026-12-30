"""Parallel CZ numerical kernel adapted from the EDA-Q team m3f_mesolve reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import numpy as np
import scipy.sparse as sp

from . import _m1_capmatrix as m1
from . import _m2_exact_ham as m2
from . import _m3e_echo_waveform as m3e

T_NS = m1.T_GATE  # 110 ns

TRAPZ = m3e.TRAPZ

T1_NS = 22.14e3  # MEASURED, paper Table 1 (params.T1_US)

T2_NS = 4.94e3  # MEASURED, paper Table 1 (params.T2_US)

T_PHI_NS = 1.0 / (1.0 / T2_NS - 1.0 / (2.0 * T1_NS))  # 5560 ns

GAMMA_PHI = 2.0 / T_PHI_NS  # Lindblad rate for L = sqrt(g) |1><1|

NMAX_F, K_F, WCUT_F = 8, 40, 2000.0  # M3-E working point (closed propagation)

K_O = 24  # subspace for the OPEN runs (K-checked in A5)

N_F = 660  # slices for the open propagation

N_CLOSED = 1320  # slices for the closed propagation (m3e N_V)

GH_NODES = np.array([-np.sqrt(3.0), 0.0, np.sqrt(3.0)])  # 3-point Gauss-Hermite

GH_WEIGHTS = np.array([1.0 / 6.0, 2.0 / 3.0, 1.0 / 6.0])  # for a unit-variance normal


class OpenCell:
    """the M3-E exact cell, promoted to an open quantum system.

    WHY NOT ONE qt.mesolve CALL ON THE CHOI STATE.  That was tried first and it does
    not run.  The K = 40 idle subspace of this cell spans 26.4 GHz = 166 rad/ns, so a
    Schrodinger-picture adaptive integrator on the (40 x 4) = 160 dimensional Choi
    state needs of order 5e4 internal steps against a 2.6e4 dimensional sparse
    Liouvillian - hours per run - and this script needs about 10^3 of them.  The
    equivalent scheme below costs 0.7 s per run and is BETTER controlled, because
    its dissipative half is integrated in closed form instead of numerically.

    What is integrated is the same master equation, split per time slice:

        rho(t + dt) = Dissipate_dt( U_k rho(t) U_k^dag ),   U_k = exp(-i D(t_k) dt)

    with D(t) M3-E's exact interaction-picture generator, extended here to the two
    qubit flux lines,

        D(t) = [dh_c(t) G_c + dEJ_a G_a + dEJ_b G_b] (.) exp(i UU dE t) (.) mask

    and Dissipate_dt the EXACT solution of the secular Lindblad generator over dt.

      * U_k is M3-E's slice propagator verbatim, Richardson-verified there.  The
        extension matters: a quasi-static flux offset delta_i enters through
        dEJ_i(delta_i) Q_i with Q_i = -cos(phi_i), the SAME operator structure as the
        drive, so the 1/f ensemble is applied to the device's own Hamiltonian rather
        than to a fitted frequency shift.
      * Dissipate_dt is closed form, not another Trotter step.  With secular jump
        operators the Lindblad generator is a classical rate equation on the
        populations and a pure exponential on every coherence, so
            populations   p(dt)      = expm(R dt) p(0)
            coherences    rho_st(dt) = rho_st(0) exp(-Gamma_dec(s,t) dt)
        is the exact solution of that half.  The only error in the whole scheme is
        the O(dt^2) commutator between the two halves, measured in section A5 by
        doubling the slice count.

    Channels, all secular in the idle-energy eigenbasis:
      relaxation   jump sqrt(Gamma_{m->n}) |n><m| for every pair with
                   Gamma_{m->n} = sum_i G_i |<n|N_i|m>|^2 above a rate floor, N_i the
                   PROJECTED CHARGE OPERATOR of island i and G_i fixed so the
                   |1> -> |0> rate of that qubit is exactly 1/T1.  This reproduces the
                   transmon ladder - the rate scales with the charge matrix element,
                   so |11> -> |01> runs faster than |10> -> |00> - instead of imposing
                   a two-level decay on a weakly anharmonic oscillator.
      dephasing    jump sqrt(GAMMA_PHI) |k><k| on the eigenstates identified as
                   |01>, |10>, |11>, with 1/T_phi = GAMMA_PHI/2 = 1/T2 - 1/(2 T1).
    The coupler gets NEITHER channel: no T1/T2 for it is published and inventing one
    would put a made-up number into the headline.  NOT MODELLED.
    """

    def __init__(
        self,
        ec,
        ejmax,
        phi,
        nmax=NMAX_F,
        K=K_F,
        omega_cut=WCUT_F,
        n_slices=N_F,
        relax=True,
        dephase=True,
        rate_floor=1e-3,
    ):
        cp = m3e.CellProp(ec, ejmax, phi, nmax=nmax, K=K, omega_cut=omega_cut, n_slices=n_slices)
        self.cp, self.K, self.ec, self.ejmax = cp, int(K), ec, np.asarray(ejmax, float)
        self.phi = [float(x) for x in phi]
        self.nmax, self.relax, self.dephase = int(nmax), relax, dephase
        V0 = cp.V0
        self.V0, self.e0 = V0, np.asarray(cp.e0, float)
        S = 2 * nmax + 1
        dim = S**3
        idx = np.arange(dim)
        na = (idx // (S * S)) - nmax
        nb = (idx % S) - nmax
        W = cp.W

        def rot(M):
            return V0.conj().T @ (W.conj().T @ (M @ W)) @ V0

        self.GA = rot(-m2.cos_phi_op(0, nmax, 3))
        self.GB = rot(-m2.cos_phi_op(2, nmax, 3))
        self.GC = cp.G
        self.NA = rot(sp.diags(na.astype(float)))
        self.NB = rot(sp.diags(nb.astype(float)))
        V = cp.P4 / np.linalg.norm(cp.P4, axis=0)
        self.Vb = V  # bare-projected comp basis
        self.E = V0.conj().T @ V  # comp states in the eigenbasis
        self.orth_err = float(np.max(np.abs(self.E.conj().T @ self.E - np.eye(4))))
        ov = np.abs(self.E) ** 2
        self.ident = [int(np.argmax(ov[:, j])) for j in range(4)]
        self.ident_weight = [float(ov[self.ident[j], j]) for j in range(4)]
        assert len(set(self.ident)) == 4, self.ident
        i00, i01, i10, i11 = self.ident
        self.m01 = dict(a=float(abs(self.NA[i00, i10])), b=float(abs(self.NB[i00, i01])))
        self.G_a = (1.0 / T1_NS) / max(self.m01["a"] ** 2, 1e-30)
        self.G_b = (1.0 / T1_NS) / max(self.m01["b"] ** 2, 1e-30)
        floor = rate_floor / T1_NS
        jumps = []
        if relax:
            for G, N in ((self.G_a, self.NA), (self.G_b, self.NB)):
                for m in range(self.K):
                    for n in range(self.K):
                        if self.e0[m] <= self.e0[n] + 1e-12:
                            continue
                        r = G * abs(N[n, m]) ** 2
                        if r >= floor:
                            jumps.append((float(r), int(m), int(n)))
        self.jumps = sorted(jumps, reverse=True)
        self.deph_levels = [i01, i10, i11] if dephase else []
        Rpop = np.zeros((self.K, self.K))
        gout = np.zeros(self.K)
        for r, m, n in self.jumps:
            Rpop[n, m] += r
            Rpop[m, m] -= r
            gout[m] += r
        gdec = 0.5 * (gout[:, None] + gout[None, :])
        if self.deph_levels:
            pv = np.zeros(self.K)
            pv[self.deph_levels] = GAMMA_PHI
            gdec += 0.5 * (pv[:, None] + pv[None, :])
        np.fill_diagonal(gdec, 0.0)
        self.Rpop, self.gout, self.gdec = Rpop, gout, gdec
        self._cache = {}

    # ------------------------------------------------------------ hamiltonian
    def dEJ(self, i, d):
        return float(
            self.ejmax[i]
            * (abs(np.cos(np.pi * (self.phi[i] + d))) - abs(np.cos(np.pi * self.phi[i])))
        )

    def h_of(self, dc, s):
        return float(self.ejmax[1] * abs(np.cos(np.pi * (self.phi[1] + dc + s))))

    def _D(self, tm, dh, dja, djb):
        ph = np.exp(1j * m3e.UU * self.cp.dE * tm) * self.cp.mask
        D = (dh * self.GC + dja * self.GA + djb * self.GB) * ph
        return 0.5 * (D + D.conj().T)

    def _slice(self, tm, dt, dh, dja, djb):
        w, v = np.linalg.eigh(self._D(tm, dh, dja, djb))
        return (v * np.exp(-1j * m3e.UU * w * dt)) @ v.conj().T

    # -------------------------------------------------------------- dissipation
    def dissipators(self, dt):
        key = round(float(dt), 12)
        if key not in self._cache:
            from scipy.linalg import expm

            self._cache[key] = (expm(self.Rpop * dt), np.exp(-self.gdec * dt).astype(complex))
        return self._cache[key]

    def _dissipate(self, rho, dt):
        """exact secular Lindblad step on a (K, K, 16) array."""
        Mpop, Mcoh = self.dissipators(dt)
        rho *= Mcoh[:, :, None]
        K = self.K
        ii = np.arange(K)
        d = rho[ii, ii, :].reshape(K, 4, 4)
        d = np.tensordot(Mpop, d, axes=(1, 0))
        rho[ii, ii, :] = d.reshape(K, 16)
        return rho

    # ------------------------------------------------------------------ driving
    def _offsets(self, da, dc, db):
        return self.dEJ(0, da), dc, self.dEJ(2, db)

    def prop_uq(self, s_of_t, da=0.0, dc=0.0, db=0.0, n=None):
        """the exact 4x4 subspace propagator, M3-E's quantity, in the physical
        picture.  Identical to cp.propagate when da = db = dc = 0 (asserted in A4)."""
        n = int(n or self.cp.n_slices)
        dt = T_NS / n
        dja, dcc, djb = self._offsets(da, dc, db)
        Up = np.eye(self.K, dtype=complex)
        for k in range(n):
            tm = (k + 0.5) * dt
            dh = self.h_of(dcc, float(s_of_t(tm))) - self.cp.h_idle
            if abs(dh) < 1e-14 and abs(dja) < 1e-14 and abs(djb) < 1e-14:
                continue
            Up = self._slice(tm, dt, dh, dja, djb) @ Up
        ph0 = np.exp(-1j * m3e.UU * self.e0 * T_NS)
        return self.E.conj().T @ (ph0[:, None] * Up) @ self.E

    def lam_closed(self, s_of_t, n=None, rich=True, **off):
        """process matrix of the COHERENT evolution: Lambda = vec(UQ) vec(UQ)^dag.
        No density matrix is ever formed, which is why the noiseless and the 1/f
        bands cost one exact propagation each.

        Richardson-extrapolated by default, on the Lambda MATRIX rather than on the
        metrics: the slice error of the midpoint product is O(dt^2) and every entry
        of Lambda is a smooth function of dt, so (4 L(2n) - L(n))/3 removes it.  The
        guard is on the conditional phase, exactly as in m3e.prop_rich: if the two
        slice counts land on different 2 pi branches the raw fine value is returned,
        so a wrap-around can never be extrapolated into a fake improvement."""
        n = int(n or self.cp.n_slices)
        U1 = self.prop_uq(s_of_t, n=n, **off)
        if not rich:
            return lam_of_unitary(U1), U1
        U2 = self.prop_uq(s_of_t, n=2 * n, **off)
        L1, L2 = lam_of_unitary(U1), lam_of_unitary(U2)
        c1 = float(np.angle(L1[0, 5] * np.conj(L1[10, 15])))
        c2 = float(np.angle(L2[0, 5] * np.conj(L2[10, 15])))
        if abs(m3e.wrap(c2 - c1)) > 1.0:
            return L2, U2
        return (4.0 * L2 - L1) / 3.0, U2

    def lam_open(self, s_of_t, da=0.0, dc=0.0, db=0.0, n=None, dissipate=True, rich=True):
        """Richardson-extrapolated process matrix of the OPEN evolution.

        Both errors in the scheme are O(dt^2) - the midpoint slice product and the
        coherent/dissipative split - so (4 L(2n) - L(n))/3 removes both, and the
        branch guard is the same one m3e.prop_rich uses.  Richardson on an open
        propagator is legitimate here precisely BECAUSE the dissipative half is
        integrated in closed form: there is no solver tolerance to extrapolate, only
        the two dt^2 terms."""
        n = int(n or self.cp.n_slices)
        L1 = self._lam_open1(s_of_t, da, dc, db, n, dissipate)
        if not rich:
            return L1
        L2 = self._lam_open1(s_of_t, da, dc, db, 2 * n, dissipate)
        c1 = float(np.angle(L1[0, 5] * np.conj(L1[10, 15])))
        c2 = float(np.angle(L2[0, 5] * np.conj(L2[10, 15])))
        if abs(m3e.wrap(c2 - c1)) > 1.0:
            return L2
        return (4.0 * L2 - L1) / 3.0

    def _lam_open1(self, s_of_t, da=0.0, dc=0.0, db=0.0, n=None, dissipate=True):
        """one slice count, no extrapolation.  Choi state carried as (K, K, 16)."""
        n = int(n or self.cp.n_slices)
        dt = T_NS / n
        dja, dcc, djb = self._offsets(da, dc, db)
        K = self.K
        rho = (
            np.einsum("sj,tk->stjk", self.E, self.E.conj()).reshape(K, K, 16).astype(complex) / 4.0
        )
        for k in range(n):
            tm = (k + 0.5) * dt
            dh = self.h_of(dcc, float(s_of_t(tm))) - self.cp.h_idle
            if abs(dh) > 1e-14 or abs(dja) > 1e-14 or abs(djb) > 1e-14:
                # rho is (s, t, jk).  Left multiplication contracts s, right
                # multiplication contracts t, and np.matmul always contracts the
                # SECOND-to-last axis - so each side needs its own transpose.  Getting
                # this wrong is silent: the array keeps its shape and the answer is
                # wrong by O(1) rad, which is how the first version of this script
                # reported a conditional phase 0.68 rad off its own coherent limit.
                Us = self._slice(tm, dt, dh, dja, djb)
                Usc = Us.conj()
                r = np.matmul(Us, rho.reshape(K, K * 16)).reshape(K, K, 16)
                r = np.ascontiguousarray(r.transpose(1, 0, 2)).reshape(K, K * 16)
                r = np.matmul(Usc, r).reshape(K, K, 16)
                rho = np.ascontiguousarray(r.transpose(1, 0, 2))
            if dissipate:
                rho = self._dissipate(rho, dt)
        ph0 = np.exp(-1j * m3e.UU * self.e0 * T_NS)
        rho = rho * ph0[:, None, None] * ph0.conj()[None, :, None]
        Lam = 4.0 * np.einsum(
            "sm,stjk,tn->mjnk", self.E.conj(), rho.reshape(K, K, 4, 4), self.E, optimize=True
        )
        return Lam.reshape(16, 16)

    # ------------------------------------------------- qutip cross-check (A5)

    # ------------------------------------------------------------------ readout
    @staticmethod
    def zframe(Lam):
        """the four single-qubit Z phases a flux-pulse CZ always carries, read off
        the diagonal blocks: theta_j = angle Lam[(j,j),(0,0)], and the frame that
        removes them EXACTLY (m3e's psi, up to a global phase on qubit a)."""
        d = 4
        th = np.array([float(np.angle(Lam[j * d + j, 0])) for j in range(d)])
        return th, np.array([th[0], th[1], th[2], th[1] + th[2] - th[0]])

    @staticmethod
    def zcal(Lam, psi):
        """Lam'[(m,j),(n,k)] = exp(-i psi_m) Lam[(m,j),(n,k)] exp(+i psi_n), i.e.
        conjugation by Z_a (x) Z_b on the OUTPUT.  Trace-preserving on the trace."""
        d = 4
        ph = np.exp(-1j * np.asarray(psi, float))
        L4 = np.asarray(Lam).reshape(d, d, d, d)
        return np.einsum("m,mjnk,n->mjnk", ph, L4, ph.conj()).reshape(d * d, d * d)

    @classmethod
    def metrics(cls, Lam, zcal=True):
        """everything needed for one waveform, from the 16x16 process matrix.

        Conventions, all inherited from c2/c3/m3e so the numbers are formally
        comparable with C4/C5:
          f_pro  = Re(u^dag Lam u) / (d Tr Lam),  u = vec(diag(1,1,1,-1)).
                   For a unitary U this is |Tr(ideal^dag U)|^2 / d^2 exactly, and
                   Tr Lam = d, so it is the norm-normalised process fidelity: it does
                   NOT punish a uniform loss of trace.  That loss is reported
                   separately as tr_ret and enters f_pro_tp.
          f_pro_tp = Re(u^dag Lam u) / d^2, the honest entanglement fidelity of a
                   non-trace-preserving map (leakage + relaxation + dephasing all
                   reduce it).
          f_avg  = (4 min(f_pro,1) + 1)/5.
          cond   = angle( Lam[(00),(01)] conj(Lam[(10),(11)]) ), which equals m3e's
                   theta00-theta01-theta10+theta11 for a diagonal unitary.
        The headline is the Z-CALIBRATED one: Lam is first conjugated by the optimal
        output Z frame.  For a rank-one Lam this reduces to m3e.metrics(UQ)
        IDENTICALLY - section A1 asserts it to machine precision.
        """
        d = 4
        u = np.zeros((d, d), complex)
        u[np.arange(d), np.arange(d)] = np.array([1.0, 1.0, 1.0, -1.0])
        flat_ideal = u.reshape(-1)
        Lam = np.asarray(Lam, complex)
        th, psi = cls.zframe(Lam)
        Lz = cls.zcal(Lam, psi) if zcal else Lam
        tr = float(np.trace(Lz).real)
        num = complex(flat_ideal.conj() @ Lz @ flat_ideal)
        f_pro = float(num.real / max(d * tr, 1e-30))
        f = (4.0 * min(max(f_pro, 0.0), 1.0) + 1.0) / 5.0

        def coherence(a, b):
            return complex(Lz[a * d + a, b * d + b])

        cond = m3e.wrap(np.angle(coherence(0, 1) * np.conj(coherence(2, 3))))
        P = np.abs(Lam) ** 2
        return dict(
            f_pro=f_pro,
            f_pro_abs=float(abs(num) / max(d * tr, 1e-30)),
            f_pro_tp=float(num.real / (d * d)),
            f_avg=f,
            tr=tr,
            tr_ret=tr / d,
            leak=1.0 - tr / d,
            cond=cond,
            cond_err=m3e.wrap(cond - np.pi),
            c01=coherence(0, 1),
            c23=coherence(2, 3),
            swap=float(P[1 * d + 1, 2 * d + 2] + P[2 * d + 2, 1 * d + 1]),
            coh=float(min(abs(coherence(j, 0)) / max(tr / d, 1e-30) for j in range(1, d))),
            pop=float(min(abs(coherence(j, j)) / max(tr / d, 1e-30) for j in range(d))),
            theta=[float(x) for x in th],
            zframe=[float(x) for x in psi],
            herm=float(np.max(np.abs(Lam - Lam.conj().T))),
            pos=float(min(np.linalg.eigvalsh((Lam + Lam.conj().T) / 2.0).real)),
        )


def lam_of_unitary(U):
    """the process matrix of a unitary in THIS script's convention,
    Lam[(m,j),(n,k)] = U[m,j] conj(U[n,k]) (row index m*d+j).  Used only by the
    section-A self-test, which pins the metric convention to m3e's analytically."""
    U = np.asarray(U, complex)
    return np.einsum("mj,nk->mjnk", U, U.conj()).reshape(U.shape[0] ** 2, U.shape[0] ** 2)


def ensemble_lam(nc, command, sig, dissipative, n=None):
    """quasi-static 1/f ensemble over the THREE cell flux lines: 3-point
    Gauss-Hermite per line (nodes +-sqrt(3) sigma and 0, weights 1/6, 2/3, 1/6),
    27 runs, averaged at the density-matrix level.  Averaging the Choi state is the
    correct thing to do here and not a shortcut: the process matrix is linear in it,
    so E[Lam(delta)] = Lam of the averaged state, and for noise that is static on a
    110 ns gate the ensemble is over STATIC HAMILTONIANS, not over a Markovian
    bath - which is exactly the regime where a Lindblad dephasing term would be the
    wrong model.  APPROX: 3 nodes per line integrate the exponential phase response
    with a 5th-order-exact quadrature, so the tail of the Gaussian is underweighted."""
    run = nc.lam_open if dissipative else nc.lam_closed

    def one(**off):
        return run(command, n=n, **off)[0] if not dissipative else run(command, n=n, **off)

    if sig <= 0.0:
        return one()
    acc = np.zeros((16, 16), complex)
    for ia, xa in enumerate(GH_NODES):
        for ic, xc in enumerate(GH_NODES):
            for ib, xb in enumerate(GH_NODES):
                w = GH_WEIGHTS[ia] * GH_WEIGHTS[ic] * GH_WEIGHTS[ib]
                acc += w * one(da=xa * sig, dc=xc * sig, db=xb * sig)
    return acc
