"""Parallel CZ numerical kernel adapted from the EDA-Q team r5_calibrate reference."""

# ruff: noqa: N802, N803, N806, F841
from __future__ import annotations

import numpy as np

EPS_DIR = np.array([0.55, -0.45, 0.85])

DU_DIR = np.array([1.20, -0.80, -1.30])  # 1.2 + 0.8 - 1.3 = +0.7  (frustrated)

DW_DIR = np.array([-0.70, 0.90, 0.40])  # -0.7 - 0.9 + 0.4 = -1.2 (frustrated)

G0_DIR = np.array([1.0, 0.96, 0.92])

PF_DIR = np.array([1.0, 0.9998, 1.0002])


def make_cfg(v):
    KF = v["KF"]
    return dict(
        eps0=tuple(v["e0"] * EPS_DIR),
        KF=KF,
        KE=KF * v["kr"],
        c_ph=v["cs"],
        c_th=v["cs"],
        g_ph=0.10,
        g_th=0.10,
        B_u=v["Bs"],
        B_w=v["Bs"] * 1.0,
        DU=tuple(v["du"] * DU_DIR),
        DW=tuple(v["dw"] * DW_DIR),
        gamma0=tuple(v["g0"] * G0_DIR),
        gscale=1.0,
        p_floor=tuple(1.0 - v["pf"] * PF_DIR),
        box=(v["bx"], v["bx"]),
        penalty=20.0,
    )
