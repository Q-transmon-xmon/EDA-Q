"""Real native Metal interfaces: units, geometry semantics, nets and replacement."""

import copy
import math
from dataclasses import replace

import pytest
from shapely import affinity

from edaq.pdk.metal._dependency import require_quantum_metal

try:
    require_quantum_metal()
except ImportError as exc:
    pytest.skip(str(exc), allow_module_level=True)
pytest.importorskip("klayout.db")

from edaq.core import Design
from edaq.devices.metal_component import import_metal_component, metal_component_library
from edaq.interfaces.analysis import AnalysisContext, layout_snapshot
from edaq.layout.metal_prototype import build_metal_grid_prototype
from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal.export import write_review_geometry
from edaq.pdk.metal.runtime import MetalSession
from edaq.topology import custom_topology, generate_topology


@pytest.fixture(scope="module")
def provider():
    return MetalProvider()


def test_catalog_options_and_default_process_are_separate(provider):
    assert {e.category for e in provider.catalog.elements.values()} >= {
        "qubits",
        "couplers",
        "resonators",
        "tlines",
        "terminations",
        "lumped",
    }
    schema = provider.catalog.parameters("metal.qubits.TransmonPocket6")
    assert {"pos_x", "connection_pads", "pad_width", "_default_connection_pads"} <= schema.keys()
    readout = "metal.resonators.ReadoutResFC"
    defaults = provider.component_options(readout)
    assert defaults["layer_subtract"] == provider.catalog.parameters(readout)["layer"]
    assert provider.component_options(readout, options={"layer": "3"})["layer_subtract"] == "3"
    assert (
        provider.component_options(readout, options={"layer_subtract": "2"})["layer_subtract"]
        == "2"
    )
    assert provider.technology.status == "unqualified_defaults"
    assert provider.provenance()["process_assumptions"]["stackup"] is None
    custom = replace(provider.technology, name="explicit_process", status="test_deck")
    assert MetalProvider(technology=custom).technology is custom
    with pytest.raises(NotImplementedError, match="fabrication-junction"):
        provider.junction(10, 20)


def test_qroute_profile_uses_explicit_native_endpoint_fixture(provider):
    profile = provider.profile("metal.tlines.RouteStraight")
    assert profile.kind == "route"
    assert profile.terminal_roles == {"start": ("electrical",), "end": ("electrical",)}


def test_geometry_flags_exactly_match_native_columns_and_junction_stays_helper(provider):
    session = MetalSession(provider.catalog)
    cell = session.create(
        "metal.qubits.TransmonPocket6", options={"connection_pads": {"E": {"loc_W": 1, "loc_H": 1}}}
    )
    raw = {
        (table, row["name"]): row
        for table, frame in session.design.qgeometry.tables.items()
        for _, row in frame[frame.component == cell.component.id].iterrows()
    }
    rows = cell.geometry()
    assert any(not r["subtract"] and not r["helper"] for r in rows)
    assert any(r["subtract"] and not r["helper"] for r in rows)
    for row in rows:
        assert row["subtract"] == bool(raw[row["table"], row["name"]]["subtract"])
        assert row["helper"] == (
            bool(raw[row["table"], row["name"]]["helper"]) or row["table"] == "junction"
        )
    assert all(r["helper"] for r in rows if r["table"] == "junction")


def test_pin_si_pose_rebuild_and_strict_bindings(provider):
    design = Design("metal_pose", pdk=provider)
    library = metal_component_library(provider)
    identifier = "metal.qubits.TransmonCross"
    options = {"connection_pads": {"ro": {"connector_location": 0}}}
    base = provider.catalog.create(identifier, **options).ports()[0]
    q = library.devices[identifier].create(
        design,
        "Q",
        pos_x="1mm",
        pos_y="2mm",
        rotation="90deg",
        native_options=options,
        terminal_bindings={"ro": {"role": "readout"}},
    )
    pin = q.get_terminal("ro")
    assert math.dist(pin.position, (1e-3 - base["position"][1], 2e-3 + base["position"][0])) < 1e-12
    assert pin.direction == pytest.approx((base["direction"] + 90) % 360)
    assert pin.width == pytest.approx(10e-6)
    assert pin.interface == "electrical"
    before = pin.position
    q.update_options(pos_x="3mm")
    assert q.get_terminal("ro").position[0] == pytest.approx(before[0] + 2e-3)
    with pytest.raises(ValueError, match="Unknown Metal option"):
        provider.catalog.create(identifier, connection_pads={"bad": {"clwa_width": "10um"}})
    with pytest.raises(ValueError, match="stay electrical"):
        library.devices[identifier].create(
            design,
            "bad",
            native_options=options,
            terminal_bindings={"ro": {"interface": "capacitive"}},
        )
    assert "bad" not in design.components
    with pytest.raises(ValueError, match="Unmapped Metal layer"):
        library.devices[identifier].create(design, "bad_layer", native_options={"layer": 7})
    design.variables["custom_width"] = "14um"
    variable = library.devices[identifier].create(
        design,
        "variable",
        native_options={"connection_pads": {"ro": {"claw_cpw_width": "custom_width"}}},
    )
    assert variable.get_terminal("ro").width == pytest.approx(14e-6)


def test_imported_native_snapshot_preserves_solver_inputs(provider):
    cell = provider.catalog.create("metal.qubits.TransmonCross", cross_width="25um")
    design = Design("snapshot", pdk=provider)
    q = import_metal_component(design, cell, name="Q")
    snapshot = layout_snapshot(design)
    assert snapshot["components"]["Q"]["native_model"]["junction_models"]
    revision = AnalysisContext.for_layout(design).revision
    cell.component.options.cross_width = "40um"
    cell.component.rebuild()
    design.rebuild("Q")
    assert AnalysisContext.for_layout(design).revision == revision
    with pytest.raises(ValueError, match="immutable snapshots"):
        q.update_options(pos_x="2mm")
    q.analysis_model["native"]["parsed_options_native"]["cross_width"] = 0.04
    assert AnalysisContext.for_layout(design).revision != revision


def test_shared_native_route_resolves_real_endpoints_and_nets(provider):
    import numpy as np

    session = MetalSession(provider.catalog)
    for name, x, orientation in (("A", -1.5, 0), ("B", 1.5, 180)):
        session.create(
            "metal.terminations.LaunchpadWirebond",
            name=name,
            options={"pos_x": x, "orientation": orientation},
        )
    route = session.create(
        "metal.tlines.RouteStraight",
        options={
            "pin_inputs": {
                "start_pin": {"component": "A", "pin": "tie"},
                "end_pin": {"component": "B", "pin": "tie"},
            }
        },
    )
    assert len(route.ports()) == 2
    assert not session.design.net_info.empty
    assert all(p["net_id"] > 0 for p in route.ports())
    for pin, name in zip(route.ports(), ("A", "B"), strict=True):
        native = session.design.components[name].pins["tie"]
        assert math.dist(pin["position"], native["middle"] * session.scale) < 1e-12
    second = MetalSession(provider.catalog)
    for name, x, orientation in (("A", -1.5, 0), ("B", 1.5, 180)):
        second.create(
            "metal.terminations.LaunchpadWirebond",
            name=name,
            options={"pos_x": x, "orientation": orientation},
        )
    anchored = second.create(
        "metal.tlines.RouteAnchors",
        options={
            "pin_inputs": {
                "start_pin": {"component": "A", "pin": "tie"},
                "end_pin": {"component": "B", "pin": "tie"},
            },
            "anchors": {0: np.array([0.0, 0.5])},
        },
    )
    design = Design("anchored_import", pdk=provider)
    import_metal_component(design, anchored, name="route")
    assert AnalysisContext.for_layout(design).revision


def test_raw_review_export_and_zero_area_source_diagnostic(provider, tmp_path):
    cell = provider.catalog.create("metal.resonators.ReadoutResFC")
    for extension in ("gds", "oas"):
        report = cell.write(tmp_path / f"readout.{extension}")
        assert report["passed"] and report["semantics"] == "raw_review_not_fabrication_masks"
        assert report["zero_area_native_rows"][0]["name"] == "ro_etch_1"
    # The real curved lumped resonator exceeds the GDS writer vertex threshold.
    large = provider.catalog.create("metal.resonators.ResonatorLumped")
    assert large.write(tmp_path / "large.gds")["passed"]


@pytest.mark.parametrize("profile", ("TransmonPocket6", "TransmonCross", "TransmonStar"))
@pytest.mark.parametrize("finger_length", ("0um", "20um"))
def test_replacement_uses_native_endpoints_and_keeps_capacitor_dc_nodes_separate(
    provider, profile, finger_length
):
    prototype = build_metal_grid_prototype(
        generate_topology("grid", rows=1, columns=2),
        provider=provider,
        profiles=(profile,),
        coupler_options={"finger_length": finger_length},
    )
    report = prototype.verify()
    assert report["geometry_passed"], report["errors"]
    assert report["endpoint_checks"] == 4
    internal = prototype.design.connectivity.field_links["INTERNAL_C000"]
    assert internal.metadata["internal_device_relation"]
    assert len(prototype.design.connectivity.nets) == 2
    assert not any(
        {("C000", "north_end"), ("C000", "south_end")}
        <= {(e.component, e.terminal) for e in n.endpoints}
        for n in prototype.design.connectivity.nets.values()
    )


def test_sparse_topology_omits_unused_connector_geometry(provider):
    graph = custom_topology(positions={"A": (0, 0), "B": (1, 0), "C": (0, 1)}, edges=[("A", "B")])
    prototype = build_metal_grid_prototype(graph, provider=provider, profiles=("TransmonCross",))
    assert prototype.verify()["geometry_passed"]
    assert set(prototype.cells["A"].component.pins) == {"E"}
    assert not prototype.cells["C"].component.pins
    assert not any("connector" in r["name"] for r in prototype.rows["C"])


def test_verifier_detects_open_cpw_and_overlapping_foreign_conductor(provider):
    prototype = build_metal_grid_prototype(
        generate_topology("grid", rows=1, columns=2), provider=provider
    )
    assert prototype.verify()["geometry_passed"]
    route = prototype.rows["L000a"]
    original = copy.deepcopy(route)
    frame = prototype.design.geometry.polygons
    index = frame[frame.component_name == "L000a"].index[0]
    before = frame.loc[index, "geometry"]
    frame.loc[index, "geometry"] = affinity.translate(before, yoff=50e-6)
    assert any("v4 geometry changed" in e for e in prototype.verify()["errors"])
    frame.loc[index, "geometry"] = before
    for row in route:
        row["geometry"] = affinity.translate(row["geometry"], yoff=50e-6)
    assert any("open conductor joint" in e for e in prototype.verify()["errors"])
    prototype.rows["L000a"] = original
    for row in prototype.rows["L000b"]:
        if not row["subtract"]:
            row["geometry"] = prototype.rows["L000a"][0]["geometry"]
    assert any("Unintended conductor proximity" in e for e in prototype.verify()["errors"])


def test_invalid_geometry_is_rejected_and_pose_not_ignored(provider, tmp_path):
    from shapely.geometry import Polygon

    row = {
        "name": "bad",
        "chip": "main",
        "layer": 1,
        "subtract": False,
        "helper": False,
        "simulation_junction": False,
        "geometry": Polygon([(0, 0), (2e-6, 2e-6), (2e-6, 0), (0, 2e-6), (0, 0)]),
    }
    with pytest.raises(ValueError, match="Invalid native Metal geometry"):
        write_review_geometry([row], tmp_path / "bad.gds")
    with pytest.raises(ValueError, match="absolute points"):
        metal_component_library(provider).devices["metal.tlines.PolylineCPW"].create(
            Design(pdk=provider), "bad_pose", pos_x="1mm"
        )
