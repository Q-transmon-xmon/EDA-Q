"""Numerical regressions for AEDT network reduction and convergence reporting."""

from types import SimpleNamespace

import numpy as np
import pytest

from edaq.electromagnetics._ansys_ports import _terminal_network
from edaq.electromagnetics.ansys import _convergence, _read_capacitance_matrix


def test_parallel_gap_port_reduces_equal_branch_voltages():
    rf = pytest.importorskip("skrf")
    frequency = rf.Frequency.from_f([4], unit="GHz")
    # 100-ohm native reference, two independent 200-ohm loads in parallel.
    network = rf.Network(frequency=frequency, s=np.array([np.eye(2) / 3]), z0=100, name="two_gaps")
    network.port_names = ["P1G2", "P1G1"]
    reduced = _terminal_network(network, [(SimpleNamespace(resistance_ohm=50), ["P1G1", "P1G2"])])
    assert reduced.nports == 1
    assert reduced.z[0, 0, 0] == pytest.approx(100)
    assert reduced.s[0, 0, 0] == pytest.approx(1 / 3)


def test_hfss_native_convergence_flag_includes_minimum_pass_rule(tmp_path):
    report = tmp_path / "convergence.prop"
    report.write_text("Target : 1\nCurrent : N/A\nConverged : No\n")
    assert _convergence(tmp_path)[report.name] == {"target": 1, "converged": False}


def test_q3d_refuses_spurious_zero_self_capacitance(tmp_path):
    path = tmp_path / "capacitance.csv"
    path.write_text("C Units:fF\nCapacitance Matrix\n,a,\na,0\n\n")
    scene = SimpleNamespace(conductors={"a": None}, conductor_nets={"a": "a"}, grounds=())
    with pytest.raises(RuntimeError, match="Invalid Q3D Maxwell"):
        _read_capacitance_matrix(scene, path)
