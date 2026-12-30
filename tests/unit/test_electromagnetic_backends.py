"""Regression tests for geometry, solver dispatch and native result formats."""

import json
from types import SimpleNamespace

import pytest
from shapely.geometry import box

from edaq.core import Component, Design
from edaq.electromagnetics import EMPort, EMService, EMStudy, make_em_request, quantize_josephson
from edaq.electromagnetics._scene import _scene
from edaq.electromagnetics.ansys import _read_capacitance_matrix
from edaq.electromagnetics.palace import _config, _results
from edaq.interfaces.analysis import BackendUnavailable, CalculationResult, Quantity
from edaq.pdk.providers import ReferenceTestProvider


class TwoPads(Component):
    def make(self):
        self.add_geometry(box(-2e-4, -1e-4, -1e-4, 1e-4), "base_metal")
        self.add_geometry(box(1e-4, -1e-4, 2e-4, 1e-4), "base_metal")

    def get_contact_points(self):
        return {}


@pytest.fixture
def coupon():
    design = Design("coupon", chip_size=(1e-3, 1e-3), pdk=ReferenceTestProvider())
    design.add_component(TwoPads, "pads")
    return design


def test_selected_study_and_ground_are_bound_to_layout_revision(coupon):
    left = (-1.5e-4, 0)
    floating = make_em_request(coupon, EMStudy("capacitance", ground_plane=False), backend="a")
    grounded = make_em_request(
        coupon,
        EMStudy("capacitance", ground_plane=False, ground_points_m=(left,)),
        backend="a",
    )
    assert grounded.context != floating.context
    assert _scene(grounded).grounds == ("conductor_1",)
    assert not _scene(floating).grounds
    assert _scene(make_em_request(coupon, EMStudy("capacitance"))).grounds == ("conductor_1",)

    class Backend:
        operations = frozenset({"electromagnetics.solve"})

        def __init__(self, name, kind):
            self.name = name
            self.studies = frozenset({kind})

        def evaluate(self, request):
            return CalculationResult(request.identity, request.context, {}, self.name)

    service = EMService([Backend("a", "capacitance"), Backend("b", "eigenmode")])
    assert service.evaluate(grounded).backend == "a"
    with pytest.raises(BackendUnavailable, match="capacitance"):
        service.evaluate(make_em_request(coupon, EMStudy("eigenmode"), backend="a"))


def test_palace_driven_preserves_phase_and_uses_distinct_excitations(coupon, tmp_path):
    port_a = EMPort("A", (-1e-4, -5e-5), (1e-4, -5e-5), 2e-5)
    load = EMPort("load", (-1e-4, 0), (1e-4, 0), 2e-5, resistance_ohm=0, inductance_h=1e-9)
    port_b = EMPort("B", (-1e-4, 5e-5), (1e-4, 5e-5), 2e-5)
    study = EMStudy(
        "driven", ground_plane=False, ports=(port_a, load, port_b), frequencies_hz=(4e9,)
    )
    scene = _scene(make_em_request(coupon, study))
    groups = {
        "air": 1,
        "substrate": 2,
        "outer": 3,
        "ports": {"A": 6, "load": 7, "B": 8},
        "conductors": dict(zip(scene.conductors, (4, 5), strict=True)),
    }
    config = json.loads(json.dumps(_config(scene, groups)))
    excited = config["Boundaries"]["LumpedPort"]
    assert [p.get("Excitation") for p in excited] == [1, None, 3]
    folder = tmp_path / "results"
    folder.mkdir()
    (folder / "port-S.csv").write_text(
        "f (GHz),|S[1][1]| (dB),arg(S[1][1]) (deg.),|S[3][1]| (dB),arg(S[3][1]) (deg.),"
        "|S[1][3]| (dB),arg(S[1][3]) (deg.),|S[3][3]| (dB),arg(S[3][3]) (deg.)\n"
        "4,-inf,nan,-6.020599913279624,90,-6.020599913279624,90,-inf,0\n",
        encoding="utf-8",
    )
    outputs, evidence = _results(tmp_path, study, groups)
    assert evidence["ports"] == ["A", "B"]
    assert outputs["point.1.S.2.1.imag"] == Quantity(0.5, "dimensionless")
    assert outputs["point.1.Z.2.1.imag"].to("ohm").value == pytest.approx(40)
    assert outputs["point.1.Y.2.1.imag"].to("siemens").value == pytest.approx(-0.016)


def test_q3d_maxwell_reader_stops_at_conductance_matrix(tmp_path):
    path = tmp_path / "capacitance.csv"
    path.write_text(
        "C Units:fF, G Units:mho\n\nCapacitance Matrix\n,b,a,\nb,20,-3\na,-3,12\n\n"
        "Conductance Matrix\n,b,a,\nb,0,0\na,0,0\n",
        encoding="utf-8",
    )
    scene = SimpleNamespace(conductors={"a": None, "b": None}, grounds=())
    values, evidence = _read_capacitance_matrix(scene, path)
    assert evidence["conductors"] == ["a", "b"]
    assert values["C.1.1"].to("fF").value == pytest.approx(12)
    assert values["C.2.1"].to("fF").value == pytest.approx(-3)


def test_open_magnetic_current_sheet_requires_return_path(coupon):
    feed = EMPort("feed", (-1e-4, 0), (1e-4, 0), 2e-5)
    study = EMStudy("inductance", ground_plane=False, ports=(feed,))
    with pytest.raises(ValueError, match="continuous metal return path"):
        _scene(make_em_request(coupon, study))


def test_palace_eigenmode_selection_keeps_native_epr_indices(coupon, tmp_path):
    junction = EMPort("junction", (-1e-4, 0), (1e-4, 0), 2e-5, 0, 10e-9)
    study = EMStudy("eigenmode", ground_plane=False, ports=(junction,), target_hz=6e9, modes=1)
    root = tmp_path / "results"
    root.mkdir()
    (root / "eig.csv").write_text("m,Re{f} (GHz)\n1,4\n2,6\n3,7\n", encoding="utf-8")
    (root / "port-EPR.csv").write_text("m,p[1]\n1,0.2\n2,0.8\n3,0.3\n", encoding="utf-8")
    outputs, evidence = _results(tmp_path, study, {})
    assert evidence["solution_indices"] == [2]
    assert outputs["mode.1.port.1.participation"].value == pytest.approx(0.8)
    request = make_em_request(coupon, study, backend="palace")
    result = CalculationResult(
        request.identity, request.context, outputs, "palace", {**evidence, "study": "eigenmode"}
    )
    quantized = quantize_josephson(result, ("junction",))
    assert quantized.evidence["source_request_id"] == request.identity
    assert quantized.outputs["mode.1.anharmonicity"].to("MHz").value == pytest.approx(-176.1883)
