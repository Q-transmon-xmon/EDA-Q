"""Native multi-device composition: obstacle routing, PDK contracts and failures."""

from dataclasses import replace

import pytest

from edaq.pdk.metal._dependency import require_quantum_metal

try:
    require_quantum_metal()
except ImportError as exc:
    pytest.skip(str(exc), allow_module_level=True)
pytest.importorskip("klayout.db")

from edaq.interfaces.analysis import layout_snapshot
from edaq.layout.metal_composition import MetalLayout
from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal.runtime import MetalSession
from edaq.pdk.technology import CPWProfile, MaskLayer
from edaq.topology import generate_topology


@pytest.fixture(scope="module")
def provider():
    return MetalProvider()


def pads(provider, *, angle=0):
    layout = MetalLayout(provider)
    layout.add(
        "metal.terminations.LaunchpadWirebond",
        "left",
        role="feedline",
        options={"pos_x": "-2mm", "orientation": angle},
    )
    layout.add(
        "metal.terminations.LaunchpadWirebond",
        "right",
        role="feedline",
        options={"pos_x": "2mm", "orientation": 180 + angle},
    )
    return layout


def test_catalog_includes_upstream_user_components(provider):
    assert "metal.user_components.BridgeFreeJunction" in provider.catalog.elements
    assert "metal.user_components.MyQComponent" in provider.catalog.elements


def test_native_failed_build_rolls_back_geometry_and_preserves_existing(provider):
    session = MetalSession(provider.catalog)
    original = session.create("metal.terminations.LaunchpadWirebond", name="keep")
    with pytest.raises(ValueError):
        session.create("metal.terminations.LaunchpadWirebond", name="keep")
    assert session.design.components["keep"] is original.component
    with pytest.raises(ValueError):
        session.create(
            "metal.user_components.BridgeFreeJunction",
            name="broken",
            options={"wire_width": "100um"},
        )
    assert set(session.design.components) == {"keep"}
    assert all(
        set(frame.component) <= {original.component.id}
        for frame in session.design.qgeometry.tables.values()
    )


def test_obstacle_route_and_verified_readback(provider, tmp_path):
    layout = pads(provider)
    layout.add(
        "metal.sample_shapes.Rectangle", "obstacle", options={"width": "500um", "height": "1mm"}
    )
    layout.connect("wire", ("left", "tie"), ("right", "tie"))
    assert len(layout.routes[0]["points_m"]) > 2
    assert all(p["net_id"] > 0 for p in layout.cells["wire"].ports())
    report = layout.write(tmp_path)
    assert report["geometry_passed"], report["errors"]
    assert all(r["passed"] for r in report["readback"])
    design = layout.to_design()
    assert len(design.connectivity.nets) == 1
    assert not design.connectivity.validate()
    assert not report["fabrication_released"]
    with pytest.raises(ValueError, match="already used"):
        layout.connect("reuse", ("left", "tie"), ("right", "tie"))


def test_angled_native_pin_access(provider):
    layout = pads(provider, angle=30)
    layout.connect("angled", ("left", "tie"), ("right", "tie"))
    assert layout.verify()["geometry_passed"]


@pytest.mark.parametrize("kind,pin", [("OpenToGround", "open"), ("ShortToGround", "short")])
def test_actual_open_and_ground_termination(provider, kind, pin):
    layout = MetalLayout(provider)
    layout.add(
        "metal.terminations.LaunchpadWirebond", "pad", role="feedline", options={"pos_x": "-1mm"}
    )
    layout.add("metal.terminations." + kind, "end", role="feedline", options={"pos_x": "1mm"})
    layout.connect("wire", ("pad", "tie"), ("end", pin))
    report = layout.verify()
    assert report["geometry_passed"], report["errors"]
    assert report["physical_terminations_checked"] == 1


def test_native_dependency_routes_share_session(provider):
    layout = pads(provider)
    layout.add(
        "metal.tlines.RouteStraight",
        "route",
        options={
            "pin_inputs": {
                "start_pin": {"component": "left", "pin": "tie"},
                "end_pin": {"component": "right", "pin": "tie"},
            }
        },
    )
    assert layout.verify()["geometry_passed"]
    assert len(layout.to_design().connectivity.nets) == 1


def test_mixed_qubit_capacitor_tee_resonator_and_package(provider):
    layout = MetalLayout(provider, chip_size=(12e-3, 12e-3))
    layout.add("metal.qubits.TransmonInterdigitated", "Q", options={"pos_x": "-2mm"})
    layout.add(
        "metal.lumped.CapNInterdigital", "C", options={"pos_y": "0.525mm", "orientation": 90}
    )
    layout.add("metal.couplers.CoupledLineTee", "T", options={"pos_x": "2mm", "pos_y": "0.525mm"})
    layout.add(
        "metal.terminations.LaunchpadWirebond",
        "P",
        options={"pos_x": "4mm", "pos_y": "0.525mm", "orientation": 180},
    )
    layout.add(
        "metal.resonators.ReadoutResFC",
        "R",
        role="feedline",
        options={"pos_x": "2mm", "pos_y": "-2mm"},
    )
    for name, left, right in [
        ("QC", ("Q", "bus2"), ("C", "north_end")),
        ("CT", ("C", "south_end"), ("T", "prime_start")),
        ("TP", ("T", "prime_end"), ("P", "tie")),
        ("TR", ("T", "second_end"), ("R", "readout")),
    ]:
        layout.connect(name, left, right)
    report = layout.verify()
    assert report["geometry_passed"], report["errors"]
    assert report["routes"] == 4
    design = layout.to_design()
    groups = [
        {(e.component, e.terminal) for e in net.endpoints}
        for net in design.connectivity.nets.values()
    ]
    assert len(groups) == 3
    assert any({("T", "prime_start"), ("T", "prime_end")} <= group for group in groups)
    assert not any({("C", "north_end"), ("C", "south_end")} <= group for group in groups)
    assert not any({("T", "prime_start"), ("T", "second_end")} <= group for group in groups)
    assert design.get_component("T").analysis_model["internal_links"][0]["mechanism"] == "field"
    assert any(
        link.metadata.get("native_model") == "metal.lumped.CapNInterdigital"
        for link in design.connectivity.field_links.values()
    )


def test_align_replacement_uses_actual_port_frame(provider):
    layout = pads(provider, angle=30)
    layout.align(("right", "tie"), ("left", "tie"), distance=1e-3)
    pins = [layout.interfaces(n)["pins"][0] for n in ("left", "right")]
    import math

    assert math.dist(pins[0]["position"], pins[1]["position"]) == pytest.approx(1e-3)
    assert (pins[0]["direction"] - pins[1]["direction"]) % 360 == pytest.approx(180)
    layout.connect("wire", ("left", "tie"), ("right", "tie"))
    assert layout.verify()["geometry_passed"]


def test_review_export_preserves_explicit_process_datatype_group(provider, tmp_path):
    import klayout.db as kdb

    technology = replace(provider.technology, layers={"base_metal": MaskLayer(7, datatype=2)})
    layout = pads(MetalProvider(technology=technology))
    layout.connect("wire", ("left", "tie"), ("right", "tie"))
    report = layout.write(tmp_path)
    assert report["layer_mapping"]["1"]["process_datatype"] == 2
    loaded = kdb.Layout()
    loaded.read(str(tmp_path / "layout.gds"))
    assert {(info.layer, info.datatype) for info in loaded.layer_infos()} == {(7, 8), (7, 9)}


def test_blocked_access_fails_without_partial_route(provider):
    layout = pads(provider)
    layout.add(
        "metal.sample_shapes.Rectangle",
        "blocking",
        options={"pos_x": "-1.9mm", "width": "50um", "height": "1mm"},
    )
    before = set(layout.cells)
    with pytest.raises(ValueError, match="blocked"):
        layout.connect("wire", ("left", "tie"), ("right", "tie"))
    assert set(layout.cells) == set(layout.session.design.components) == before
    assert not layout.routes


def test_pdk_swap_sets_sections_and_checks_layer_transition(provider):
    with pytest.raises(ValueError, match="collapsed"):
        MetalLayout(provider, layer_bindings={"1": "base_metal", "2": "base_metal"})
    tech = replace(
        provider.technology, name="custom", cpw={"feedline": CPWProfile(20e-6, 12e-6, 80e-6)}
    )
    layout = pads(MetalProvider(technology=tech))
    layout.connect("wire", ("left", "tie"), ("right", "tie"))
    assert layout.cells["wire"].ports()[0]["width"] == pytest.approx(20e-6)
    assert layout.verify()["geometry_passed"]
    bad = pads(provider)
    bad.replace("right", options={"trace_width": "15um"})
    with pytest.raises(ValueError, match="cross-section"):
        bad.connect("wire", ("left", "tie"), ("right", "tie"))
    with pytest.raises(ValueError, match="layer binding"):
        bad.add("metal.tlines.Airbridge", "bridge")
    assert "bridge" not in bad.session.design.components


def test_size_aware_placement_and_replace_are_atomic(provider):
    graph = generate_topology("grid", rows=1, columns=3)
    layout = MetalLayout(provider)
    layout.place_topology(
        graph, {n: {"identifier": "metal.terminations.LaunchpadWirebond"} for n in graph.nodes}
    )
    assert layout.verify()["geometry_passed"]
    old = layout.session
    with pytest.raises(ValueError, match="Unknown Metal option"):
        layout.replace(graph.nodes[0], options={"nonexistent": 1})
    assert layout.session is old
    layout.replace(graph.nodes[0], "metal.terminations.LaunchpadWirebondCoupled")
    assert layout.cells[graph.nodes[0]].identifier.endswith("Coupled")
    assert layout.verify()["geometry_passed"]


def test_coupling_regions_reach_unified_analysis_snapshot(provider):
    layout = MetalLayout(provider)
    layout.add("metal.sample_shapes.Rectangle", "a", options={"width": "100um", "height": "100um"})
    layout.add(
        "metal.sample_shapes.Rectangle",
        "b",
        options={"width": "100um", "height": "100um", "pos_x": "112um"},
    )
    regions = [layout.cells[n].geometry()[0]["name"] for n in ("a", "b")]
    intent = layout.couple("gap", ("a", regions[0]), ("b", regions[1]), maximum_gap=13e-6)
    assert intent["gap_m"] == pytest.approx(12e-6)
    snapshot = layout_snapshot(layout.to_design())
    assert snapshot["connectivity"]["field_links"]["gap"]["metadata"]["calibrated"] is False
    layout.cells["b"].component.options.pos_x = "120um"
    layout.cells["b"].component.rebuild()
    assert any("coupling region changed" in e for e in layout.verify()["errors"])


def test_crossing_detected_after_native_route_rebuild(provider):
    layout = pads(provider)
    layout.connect("wire", ("left", "tie"), ("right", "tie"))
    layout.add(
        "metal.sample_shapes.Rectangle", "short", options={"width": "100um", "height": "100um"}
    )
    assert any("crossing" in e for e in layout.verify()["errors"])
    with pytest.raises(ValueError, match="crossing"):
        layout.to_design()
