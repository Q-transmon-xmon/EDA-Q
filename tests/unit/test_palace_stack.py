"""Palace mesh and physical-group regressions for multilayer devices."""

import json
from dataclasses import replace

import pytest
from shapely.geometry import box

from edaq.core import Component, Design
from edaq.electromagnetics import (
    EMDielectric,
    EMLink,
    EMMetalLayer,
    EMStack,
    EMStudy,
    PalaceBackend,
    make_em_request,
)
from edaq.electromagnetics._scene import _scene
from edaq.electromagnetics.palace import _config
from edaq.pdk.providers import ReferenceTestProvider


class Pad(Component):
    def make(self):
        self.add_geometry(box(-40e-6, -40e-6, 40e-6, 40e-6), "base_metal")

    def get_contact_points(self):
        return {}


@pytest.fixture
def layered_design():
    design = Design("package", chip_size=(300e-6, 300e-6), pdk=ReferenceTestProvider())
    design.add_chip("lid", design.chip_size)
    design.add_component(Pad, "bottom")
    design.add_component(Pad, "top", chip="lid")
    h = 90e-6
    a = EMMetalLayer("main", ("base_metal",), 0.0, origin_m=(-60e-6, 0))
    b = EMMetalLayer("lid", ("base_metal",), h, origin_m=(60e-6, 0), kinetic_inductance_h_sq=5e-12)
    spacer = EMDielectric("spacer", (-210e-6, -150e-6, 0, 210e-6, 150e-6, h), 4.2, 1e-4)
    return design, EMStack((spacer,), (a, b))


@pytest.mark.parametrize("kind", ["wirebond", "airbridge"])
def test_link_mesh_terminals_and_elevations(layered_design, tmp_path, kind):
    gmsh = pytest.importorskip("gmsh")
    design, stack = layered_design
    h = stack.metals[1].z_m
    x = 60e-6
    leg = x if kind == "airbridge" else x / 2
    points = ((-x, 0, 0), (-leg, 0, h / 2), (leg, 0, h / 2), (x, 0, h))
    link = EMLink("package bridge", kind, points, 20e-6, 10e-6)
    study = EMStudy("capacitance", stack=replace(stack, links=(link,)), padding_m=1e-4)
    job = PalaceBackend(tmp_path).prepare(make_em_request(design, study))
    groups = json.loads((job / "manifest.json").read_text())["groups"]
    config = json.loads((job / "palace.json").read_text())
    assert groups["nets"] == {
        "conductor_1": [*groups["conductors"].values(), groups["links"][link.name]]
    }
    assert config["Boundaries"]["Terminal"] == [
        {"Index": 1, "Attributes": groups["nets"]["conductor_1"]}
    ]
    assert config["Domains"]["Materials"][1]["Attributes"] == [groups["dielectrics"]["spacer"]]
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(job / "geometry.msh"))
        for group, plane in zip(groups["conductors"].values(), stack.metals, strict=True):
            _, coords = gmsh.model.mesh.getNodesForPhysicalGroup(2, group)
            assert max(abs(coords[2::3] - plane.z_m * 1e3)) < 1e-10
        _, coords = gmsh.model.mesh.getNodesForPhysicalGroup(2, groups["links"][link.name])
        assert max(coords[2::3]) - min(coords[2::3]) >= h * 1e3
    finally:
        gmsh.finalize()


def test_finite_and_kinetic_boundaries_are_disjoint(layered_design):
    design, stack = layered_design
    scene = _scene(make_em_request(design, EMStudy("eigenmode", stack=stack)))
    groups = {
        "air": 1,
        "dielectrics": {"spacer": 2},
        "outer": 3,
        "conductors": dict(zip(scene.conductors, (4, 5), strict=True)),
        "ports": {},
    }
    boundaries = _config(scene, groups)["Boundaries"]
    assert boundaries["PEC"]["Attributes"] == [3]
    assert boundaries["Impedance"] == [{"Attributes": [5], "Ls": 5e-12}]
    assert boundaries["Conductivity"][0]["Attributes"] == [4]


@pytest.mark.parametrize("clockwise", [True, False])
def test_ground_plane_hole_has_expected_area(clockwise):
    from shapely.geometry.polygon import orient

    from edaq.electromagnetics._mesh import _surface

    gmsh = pytest.importorskip("gmsh")
    footprint = box(0, 0, 1e-3, 1e-3)
    ground = footprint.difference(box(0.2e-3, 0.2e-3, 0.8e-3, 0.8e-3))
    ground = orient(ground, sign=-1.0 if clockwise else 1.0)
    gmsh.initialize([], readConfigFiles=False)
    try:
        entity = _surface(gmsh.model.occ, ground, 0)
        assert gmsh.model.occ.getMass(*entity) == pytest.approx(ground.area * 1e6)
    finally:
        gmsh.finalize()
