"""Check the native COMSOL eigenproblem against its electrostatic low-frequency limit."""

import math
import os

import pytest
from shapely.geometry import box

from edaq.core import Component, Design
from edaq.electromagnetics import COMSOLBackend, EMPort, EMStudy, make_em_request
from edaq.pdk.providers import ReferenceTestProvider


@pytest.mark.skipif(
    os.getenv("EDAQ_RUN_COMSOL_TESTS") != "1",
    reason="Set EDAQ_RUN_COMSOL_TESTS=1 to run the licensed native solver",
)
def test_lumped_parallel_lc_includes_pad_capacitance(tmp_path):
    class Pads(Component):
        def make(self):
            self.add_geometry(box(-2e-4, -1e-4, -1e-4, 1e-4), "base_metal")
            self.add_geometry(box(1e-4, -1e-4, 2e-4, 1e-4), "base_metal")

        def get_contact_points(self):
            return {}

    design = Design("LC_coupon", chip_size=(1e-3, 1e-3), pdk=ReferenceTestProvider())
    design.add_component(Pads, "pads")
    backend = COMSOLBackend(tmp_path)
    cap = backend.evaluate(make_em_request(design, EMStudy("capacitance", ground_plane=False)))
    # Equal and opposite pad charge leaves the common mode floating.
    a = cap.outputs["C.1.1"].value
    b = cap.outputs["C.1.2"].value
    d = cap.outputs["C.2.2"].value
    pad_capacitance = (a * d - b * b) / (a + d + 2 * b)
    junction = EMPort("jj", (-1e-4, 0), (1e-4, 0), 2e-5, 0, 10e-9, 100e-15)
    eig = EMStudy("eigenmode", ground_plane=False, modes=1, target_hz=5e9, ports=(junction,))
    result = backend.evaluate(make_em_request(design, eig))
    expected = 1 / (
        2 * math.pi * math.sqrt(junction.inductance_h * (junction.capacitance_f + pad_capacitance))
    )
    assert result.outputs["mode.1.frequency"].value == pytest.approx(expected, rel=0.025)
    assert 0.97 < result.outputs["mode.1.port.1.participation"].value <= 1
