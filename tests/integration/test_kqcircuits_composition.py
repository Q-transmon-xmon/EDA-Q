"""Native KQCircuits inventory, topology composition and process-layer export."""

# ruff: noqa: E402 - optional native dependencies are checked before product imports

import importlib.util
from dataclasses import replace

import pytest

klayout = pytest.importorskip("klayout.db")
if importlib.util.find_spec("kqcircuits") is None:
    pytest.skip("Install KQCircuits to run native integration tests", allow_module_level=True)

from edaq.devices.kqcircuits_component import kqc_component_library
from edaq.layout.kqcircuits_composition import KQLayout
from edaq.pdk.kqcircuits import KQProvider
from edaq.topology import generate_topology


@pytest.fixture(scope="module")
def provider():
    return KQProvider()


def topology_devices(graph):
    return {
        name: {
            "identifier": "kqc.qubits.Swissmon",
            "role": "resonator",
        }
        for name in graph.nodes
    }


def routed_layout(provider):
    graph = generate_topology("grid", rows=1, columns=2)
    layout = KQLayout(provider, chip_size=(5e-3, 2e-3))
    layout.place_topology(graph, topology_devices(graph))
    names = list(graph.nodes)
    layout.connect("resonator_bus", (names[0], "cplr2"), (names[1], "cplr0"), role="resonator")
    layout.couple(
        "qubit_region_capacitance",
        (names[0], "1t1_signal"),
        (names[1], "1t1_signal"),
        mechanism="capacitive",
    )
    return graph, layout


def test_native_catalog_profiles_and_component_registration(provider):
    catalog = provider.catalog
    assert {
        "kqc.elements.Launcher",
        "kqc.elements.WaveguideCoplanar",
        "kqc.qubits.Swissmon",
    } <= catalog.elements.keys()
    assert {"a", "b", "r"} <= catalog.parameters("kqc.elements.Launcher").keys()

    launcher = catalog.create("kqc.elements.Launcher")
    assert launcher.ports()[0]["direction_declared"]
    assert launcher.ports()[0]["interface"] == "electrical"
    assert any(row["raw"] for row in launcher.geometry())

    swissmon = catalog.create("kqc.qubits.Swissmon")
    ports = {pin["name"]: pin for pin in swissmon.ports()}
    assert ports["drive"]["interface"] == "field"
    assert ports["cplr0"]["interface"] == "electrical"

    library = kqc_component_library(provider)
    assert library.devices.keys() == catalog.elements.keys()

    audit = catalog.validate_all()
    assert audit["passed"], {
        "source_root": audit["source_root"],
        "missing_resources": audit["source_resource_errors"],
        "failed_elements": [entry for entry in audit["elements"] if entry["status"] == "failed"],
    }
    assert audit["counts"]["abstract"] >= 2
    assert audit["counts"]["reference_only"] >= 1
    assert audit["source_resource_errors"] == []


def test_reference_only_junction_remains_a_valid_catalog_element(provider):
    native = provider.catalog.create("kqc.junctions.NoSquid")
    assert native.reference_points()["port_common"]
    assert native.ports() == []

    layout = KQLayout(provider)
    layout.add("kqc.junctions.NoSquid", "no_squid")
    design = layout.to_design()
    assert "no_squid" in design.components


def test_topology_placement_route_and_v4_net_snapshot(provider):
    graph, layout = routed_layout(provider)
    report = layout.verify()
    assert report["geometry_passed"], report["errors"]
    assert report["routes"] == 1
    assert report["coupling_intents"] == 1
    assert [pin["name"] for pin in layout.cells["resonator_bus"].ports()] == ["start", "end"]
    assert [pin["native_name"] for pin in layout.cells["resonator_bus"].ports()] == ["a", "b"]

    design = layout.to_design()
    net = design.connectivity.nets["resonator_bus"]
    assert {endpoint.component for endpoint in net.endpoints} == {
        *graph.nodes,
        "resonator_bus",
    }
    assert "qubit_region_capacitance" in design.connectivity.field_links
    assert (
        design.metadata["kqcircuits_composition"]["provider"]["process_assumptions"][
            "fabrication_pdk"
        ]
        is False
    )


def test_pdk_layer_replacement_is_applied_to_gds_and_oasis(provider, tmp_path):
    layers = dict(provider.technology.layers)
    layers["base_metal"] = replace(layers["base_metal"], layer=230, datatype=0)
    technology = replace(provider.technology, name="KQCircuits_Test_Map", layers=layers)
    custom_provider = KQProvider(technology=technology)
    _, layout = routed_layout(custom_provider)

    report = layout.write(tmp_path)
    assert report["geometry_passed"]
    for result in report["readback"]:
        assert result["passed"]
        assert "230/0" in result["layer_mapping"].values()
        exported = klayout.Layout()
        exported.read(str(tmp_path / f"layout.{result['format']}"))
        assert exported.layer(230, 0) >= 0
    assert report["fabrication_released"] is False


def test_kqc_project_reallocates_after_topology_edit(provider):
    from edaq.layout._kqc_project import _resolve_topology
    from edaq.topology import custom_topology

    graph = custom_topology(positions={"Q0": (0, 0), "Q1": (1, 0)}, edges=[("Q0", "Q1")])
    graph = graph.add_node("Q2", (0, 1)).add_edges([("Q0", "Q2")])
    spec = {
        "model": "kqc.qubits.Swissmon",
        "devices": {"Q0": {"options": {"orientation": 0}}},
        "edge_ports": [[["Q1", None], ["Q0", "cplr2"]]],
    }
    devices, plans = _resolve_topology(KQLayout(provider), graph, spec, {})
    pins = [(ep.component, ep.terminal) for plan in plans for ep in plan.endpoints]
    assert pins == [("Q0", "cplr2"), ("Q1", "cplr0"), ("Q0", "cplr1"), ("Q2", "cplr1")]
    assert devices["Q2"]["options"]["orientation"] == 180


@pytest.mark.parametrize(
    ("positions", "code"),
    [
        ([(1, 1)], "ambiguous_port"),
        ([(1, 0), (-1, 0), (0, 1), (0, -1)], "port_capacity"),
    ],
)
def test_kqc_project_reports_native_assignment_failure(provider, positions, code):
    from edaq.layout._constrained_routing import _LayoutPreflightError
    from edaq.layout._kqc_project import _resolve_topology
    from edaq.topology import custom_topology

    adjacent = {f"N{i}": p for i, p in enumerate(positions)}
    graph = custom_topology(positions={"Q": (0, 0), **adjacent}, edges=[("Q", n) for n in adjacent])
    with pytest.raises(_LayoutPreflightError) as failure:
        _resolve_topology(KQLayout(provider), graph, {"model": "kqc.qubits.Swissmon"}, {})
    issue = failure.value.report["issues"][0]
    assert (issue["code"], issue["component"]) == (code, "Q")
    assert set(issue["compatible_pins"]) == {"cplr0", "cplr1", "cplr2"}
