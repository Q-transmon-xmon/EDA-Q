"""Process-driven studies must preserve three-dimensional contacts and revisions."""

from dataclasses import replace

import pytest
from shapely.geometry import LineString

from edaq.core import Component, Design
from edaq.electromagnetics import (
    EMLink,
    EMPort,
    EMService,
    EMStack,
    EMStudy,
    build_em_request,
    qualify_em,
)
from edaq.electromagnetics._scene import _scene
from edaq.interfaces.analysis import CalculationResult, Quantity
from edaq.pdk.qualification import ProcessEvidence


class Track(Component):
    def make(self):
        self.add_geometry(LineString([(-50e-6, 0), (50e-6, 0)]), "custom", width_m=30e-6)
        self.add_terminal("edge", (-50e-6, 0), 180, width=30e-6, gap=5e-6)

    def get_contact_points(self):
        return {}


def assembly():
    d = Design("tracks", chip_size=(200e-6, 200e-6))
    d.add_chip("upper", d.chip_size)
    d.add_component(Track, "a")
    d.add_component(Track, "b", chip="upper")
    e = ProcessEvidence(
        source="coupon",
        materials={"film": {"kind": "superconductor", "source": "coupon", "london_depth_m": 90e-9}},
        stackup=tuple(
            {
                "chip": chip,
                "semantic_layer": "custom",
                "material": "film",
                "thickness_m": 50e-9,
                "z_m": z,
                "origin_m": (10e-6, 0),
            }
            for chip, z in (("main", 0), ("upper", 20e-6))
        ),
    )
    return d, e


def test_stacked_tracks_and_physical_links():
    d, e = assembly()
    study = EMStudy("capacitance", ground_points_m=((0, 0, 0),))
    scene = _scene(build_em_request(d, study=study, evidence=e))
    assert len(scene.conductors) == 2 and len(scene.grounds) == 1
    assert scene.conductors["conductor_1"].area == pytest.approx(30e-6 * 100e-6)
    assert scene.conductor_material["conductor_1"]["kinetic_inductance_h_sq"] > 0
    plane = EMStack.from_process(d, e).metals[1]
    port = EMPort.from_cpw("p", d.components["b"].terminals["edge"], length_m=5e-6, plane=plane)
    assert port.signal_m[0] == pytest.approx(-40e-6) and port.z_m == 20e-6
    link = EMLink(
        "bond", "wirebond", ((0.0, 0.0, 0.0), (80e-6, 0.0, 80e-6), (0.0, 0.0, 20e-6)), 5e-6, 5e-6
    )
    from dataclasses import asdict

    connected = replace(e, bonding={"source": "coupon", "links": [asdict(link)]})
    other = _scene(build_em_request(d, study=study, evidence=connected))
    assert len(set(other.conductor_nets.values())) == 1 and len(other.grounds) == 2
    with pytest.raises(ValueError, match="one conductor"):
        _scene(build_em_request(d, study=replace(study, ground_points_m=((0.0, 0.0),)), evidence=e))


def test_qualification_refines_real_request_and_gates_convergence():
    d, e = assembly()
    sizes = []

    class Solver:
        name = "mesh_probe"
        operations = frozenset({"electromagnetics.solve"})
        studies = {"capacitance"}

        def evaluate(self, request):
            size = request.model["em_study"]["max_element_m"]
            sizes.append(size)
            return CalculationResult(
                request.identity,
                request.context,
                {"C.1.1": Quantity(1e-15 * (1 + size * 1e3), "F")},
                self.name,
            )

    s = EMService([Solver()])
    policy = {
        "solver": "mesh_probe",
        "max_element_m": 80e-6,
        "convergence": {"relative_tolerance": 0.025, "max_passes": 2},
    }
    result = qualify_em(d, service=s, evidence=e, mesh_policy=policy, study=EMStudy("capacitance"))
    assert sizes == pytest.approx([80e-6, 56e-6])
    assert result.evidence["mesh_converged"] and result.evidence["process_revision"] == e.revision
    policy["convergence"]["relative_tolerance"] = 1e-6
    with pytest.raises(RuntimeError, match="not reached"):
        qualify_em(d, service=s, evidence=e, mesh_policy=policy, study=EMStudy("capacitance"))
