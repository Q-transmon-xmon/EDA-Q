"""Architecture regressions: substitutions, topology, process and physical failures."""

import json
import logging
from dataclasses import replace

import pytest

pytest.importorskip("klayout.db")

from edaq.export import export_compiled
from edaq.layout import (
    RoutingPolicy,
    build_layout,
    cpw_route_factory,
    default_library,
    route_bands,
)
from edaq.pdk.providers import QFoundryProvider, ReferenceTestProvider, with_technology
from edaq.pdk.technology import CPWProfile, MaskLayer
from edaq.topology import CouplingSpec, DeviceSpec, TopologySpec, rectangular_topology
from edaq.verification import validate_compiled


@pytest.fixture(scope="module")
def qfoundry():
    logging.disable(logging.CRITICAL)
    try:
        return QFoundryProvider()
    except FileNotFoundError:
        pytest.skip("Set EDAQ_QFOUNDRY_PDK to run foundry-model tests")


@pytest.mark.parametrize("rows,columns", [(1, 1), (2, 3), (3, 3)])
def test_array_scale_and_route_capacity(qfoundry, rows, columns):
    topology, placement = rectangular_topology(rows, columns)
    design = build_layout(topology, placement, pdk=qfoundry)
    expected_edges = rows * (columns - 1) + columns * (rows - 1)
    assert len(design.connectivity.capacitive_links) == 2 * expected_edges
    assert len(design.connectivity.nets) == 3 * rows * columns + expected_edges + rows
    assert design.metadata["verification"]["geometry_passed"]


def test_mixed_device_sizes_sparse_topology_and_shifted_rows(qfoundry):
    topology, placement = rectangular_topology(2, 3, coupler="floating_bridge")
    devices = tuple(
        (
            replace(d, options={"island_width": "560um", "island_height": "230um"})
            if d.name in {"Q01", "Q05"}
            else d
        )
        for d in topology.devices
    )
    topology = replace(topology, devices=devices, couplings=topology.couplings[:-2])
    # Uneven horizontal spacing and a shifted row; all paths must still consume actual terminals.
    placement = {
        n: (x + (200e-6 if n in {"Q01", "Q04"} else 0), y + (400e-6 if y > 0 else 0))
        for n, (x, y) in placement.items()
    }
    design = build_layout(topology, placement, pdk=qfoundry)
    assert design.get_component("Q01").island_width == pytest.approx(560e-6)
    assert design.metadata["verification"]["geometry_passed"]
    assert "sealed" in design.metadata["terminal_states"].values()
    assert not any(
        c.role == "coupler_flux" for c in design.components.values() if hasattr(c, "role")
    )


def test_coupler_substitution_changes_required_routes(qfoundry):
    topology, placement = rectangular_topology(1, 2)
    tuned = build_layout(topology, placement, pdk=qfoundry)
    fixed_spec = replace(
        topology, couplings=tuple(replace(e, model="floating_bridge") for e in topology.couplings)
    )
    fixed = build_layout(fixed_spec, placement, pdk=qfoundry)
    assert len(tuned.topology.nets) == len(fixed.topology.nets) + 1
    assert "flux" in tuned.get_component(topology.couplings[0].name).terminals
    assert "flux" not in fixed.get_component(topology.couplings[0].name).terminals


def test_qubit_type_substitution_reallocates_real_endpoints(qfoundry):
    topology, placement = rectangular_topology(1, 2, coupler="floating_bridge")
    original = build_layout(topology, placement, pdk=qfoundry)
    changed = replace(
        topology, devices=tuple(replace(d, model="qfoundry.fixed_qubit") for d in topology.devices)
    )
    replacement = build_layout(changed, placement, pdk=qfoundry)
    assert len(original.topology.nets) == len(replacement.topology.nets)
    assert original.get_component("Q00").get_terminal("coupler_E").position != (
        replacement.get_component("Q00").get_terminal("coupler_E").position
    )
    assert original.get_component("Q00_R").centerline_points[0] != (
        replacement.get_component("Q00_R").centerline_points[0]
    )
    assert replacement.metadata["verification"]["geometry_passed"]


def test_new_pdk_changes_primitives_profiles_rules_and_export_layers(tmp_path):
    topology, placement = rectangular_topology(2, 2, qubit="test.island", coupler="floating_bridge")
    design = build_layout(topology, placement, pdk=ReferenceTestProvider())
    assert all(e.gap == 18e-6 for e in design.connectivity.capacitive_links.values())
    assert design.get_component("Q00_XY").width == 20e-6
    assert design.metadata["routing_plan"]["lane_pitch_um"] >= 48
    paths = export_compiled(design, tmp_path)
    import klayout.db as kdb

    for key in ("quantum_gds", "carrier_gds"):
        layout = kdb.Layout()
        layout.read(paths[key])
        assert {(p.layer, p.datatype) for p in layout.layer_infos()} == {(31, 2)}
    report = json.loads((tmp_path / "verification.json").read_text())
    assert report["geometry_passed"]
    assert all(check["passed"] for check in report["mask_readback"])


def test_mask_polarity_is_applied_at_export(tmp_path):
    pdk = ReferenceTestProvider()
    pdk = with_technology(pdk, layers={"base_metal": MaskLayer(45, 3, "positive")})
    topology, placement = rectangular_topology(1, 1, qubit="test.island")
    design = build_layout(topology, placement, pdk=pdk)
    export_compiled(design, tmp_path)
    assert json.loads((tmp_path / "verification.json").read_text())["geometry_passed"]


def test_process_radius_and_per_device_readout_frequency_are_used():
    pdk = ReferenceTestProvider()
    pdk = with_technology(
        pdk, cpw={**pdk.technology.cpw, "resonator": CPWProfile(20e-6, 10e-6, 30e-6)}
    )
    topology, placement = rectangular_topology(1, 1, qubit="test.island")
    design = build_layout(
        topology,
        placement,
        pdk=pdk,
        routing=RoutingPolicy(readout_frequencies={"Q00": 6.3e9}),
    )
    assert design.get_component("Q00_R").radius == pytest.approx(30e-6)
    expected = 299792458 / (2 * 6.3e9 * 5.5**0.5)
    assert design.get_component("Q00_R").get_length() == pytest.approx(expected, abs=1e-8)
    assert design.metadata["verification"]["geometry_passed"]


def test_four_sided_package_normals_balance_and_fixed_die_capacity(tmp_path):
    from collections import Counter

    topology, placement = rectangular_topology(2, 3, qubit="test.island", coupler="floating_bridge")
    design = build_layout(topology, placement, pdk=ReferenceTestProvider())
    plan = design.metadata["package_fanout"]
    assert Counter(r["side"] for r in plan["ports"].values()) == plan["side_counts"]
    assert set(plan["side_counts"]) == {"left", "right", "top", "bottom"}
    assert max(plan["side_counts"].values()) - min(plan["side_counts"].values()) <= 1
    for key, spec in plan["ports"].items():
        name, pin = key.rsplit(".", 1)
        terminal = design.get_component(name).get_terminal(pin)
        assert terminal.direction == spec["direction"]
    for edge in ("left", "right", "top", "bottom"):
        axis = 1 if edge in {"left", "right"} else 0
        positions = sorted(r["position"][axis] for r in plan["ports"].values() if r["side"] == edge)
        span = design.chips["carrier"]["size"][axis] / 2 - plan["edge_corner_keepout_m"]
        assert positions[0] == pytest.approx(-span)
        assert positions[-1] == pytest.approx(span)
    export_compiled(design, tmp_path)
    with pytest.raises(ValueError, match="carrier size"):
        build_layout(
            topology,
            placement,
            pdk=ReferenceTestProvider(),
            routing=RoutingPolicy(carrier_die=12e-3),
        )
    old = build_layout(
        topology,
        placement,
        pdk=ReferenceTestProvider(),
        routing=RoutingPolicy(package_layout="two_sides"),
    )
    assert "package_fanout" not in old.metadata


def test_registered_route_adapter_and_injected_strategy(tmp_path):
    library = default_library()
    calls = []

    def route_adapter(design, name, **options):
        calls.append((name, options["role"]))
        return cpw_route_factory(design, name, **options)

    def strategy(design, devices, couplers, policy, *, route_factory):
        design.metadata["custom_strategy_used"] = True
        return route_bands(design, devices, couplers, policy, route_factory=route_factory)

    library.register_route("alternate_cpw", route_adapter)
    topology, placement = rectangular_topology(1, 1, qubit="test.island")
    design = build_layout(
        topology,
        placement,
        pdk=ReferenceTestProvider(),
        library=library,
        routing=RoutingPolicy(route_model="alternate_cpw"),
        router=strategy,
    )
    assert {role for _, role in calls} == {"drive", "feedline", "resonator"}
    assert len(calls) == len(design.connectivity.nets)
    assert design.metadata["custom_strategy_used"]
    assert design.metadata["verification"]["geometry_passed"]
    export_compiled(design, tmp_path)
    with pytest.raises(ValueError, match="Unknown route model"):
        build_layout(
            topology,
            placement,
            pdk=ReferenceTestProvider(),
            routing=RoutingPolicy(route_model="missing"),
        )


def test_incompatible_models_pdk_grid_ports_and_capacity_rejected(qfoundry):
    topology, placement = rectangular_topology(1, 2)
    with pytest.raises(ValueError, match="does not support model"):
        build_layout(topology, placement, pdk=ReferenceTestProvider())
    unsupported = with_technology(qfoundry, rules=replace(qfoundry.technology.rules, grid=2e-9))
    with pytest.raises(ValueError, match="1 nm"):
        build_layout(topology, placement, pdk=unsupported)
    edge = replace(topology.couplings[0], left_terminal="flux")
    with pytest.raises(ValueError, match="no compatible facing"):
        build_layout(replace(topology, couplings=(edge,)), placement, pdk=qfoundry)
    crowd = TopologySpec(
        (
            DeviceSpec("a", "qfoundry.squid"),
            DeviceSpec("b", "qfoundry.squid"),
            DeviceSpec("c", "qfoundry.squid"),
        ),
        (CouplingSpec("ab", "a", "b"), CouplingSpec("ac", "a", "c")),
    )
    with pytest.raises(ValueError, match="terminal capacity"):
        build_layout(crowd, {"a": (0, 0), "b": (3e-3, 0), "c": (6e-3, 0)}, pdk=qfoundry)


def test_unknown_options_do_not_silently_revert_to_defaults(qfoundry):
    topology, placement = rectangular_topology(1, 1)
    topology = replace(
        topology, devices=(replace(topology.devices[0], options={"island_wdth": "800um"}),)
    )
    with pytest.raises(ValueError, match="unsupported model options"):
        build_layout(topology, placement, pdk=qfoundry)
    topology, placement = rectangular_topology(1, 2, coupler="floating_bridge")
    topology = replace(
        topology, couplings=(replace(topology.couplings[0], options={"trace_wdth": "20um"}),)
    )
    with pytest.raises(ValueError, match="unsupported model options"):
        build_layout(topology, placement, pdk=qfoundry)


def test_delete_edge_preserves_closed_device_boundary(qfoundry):
    topology, placement = rectangular_topology(1, 2, coupler="floating_bridge")
    design = build_layout(replace(topology, couplings=()), placement, pdk=qfoundry)
    assert set(design.metadata["terminal_states"].values()) == {"sealed"}
    assert design.connectivity.capacitive_links == {}
    assert design.metadata["verification"]["geometry_passed"]


def test_infeasible_routing_is_rejected_and_export_rechecks_mutations(qfoundry, tmp_path):
    topology, placement = rectangular_topology(1, 2, pitch=500e-6)
    with pytest.raises(ValueError):
        build_layout(topology, placement, pdk=qfoundry)
    topology, placement = rectangular_topology(1, 1)
    design = build_layout(topology, placement, pdk=qfoundry)
    from edaq.pdk.qfoundry import box, to_shapely

    route = design.get_component("Q00_XY")
    x, y = route.get_terminal("end").position
    route.add_geometry(
        to_shapely(box(x * 1e6 - 20, y * 1e6, x * 1e6 + 20, y * 1e6 + 1300)), "base_metal"
    )
    assert not validate_compiled(design)["geometry_passed"]
    with pytest.raises(ValueError, match="blocked by geometry"):
        export_compiled(design, tmp_path)


def test_rebuild_keeps_pose_options_and_removes_stale_ports(qfoundry):
    from edaq.core.design import Design
    from edaq.elements.qubits.qf36_qubit import QF36Qubit

    design = Design(pdk=qfoundry)
    item = design.add_component(QF36Qubit, "a", pos_x="1mm", chip="quantum")
    item.add_terminal("stale", (0, 0), 0)
    item.update_options(island_width="500um")
    assert item.pos_x == 1e-3
    assert item.chip == "quantum"
    assert "stale" not in item.terminals
    assert item.get_terminal("coupler_E").position[0] == pytest.approx(1.25e-3)


@pytest.mark.slow
@pytest.mark.parametrize("variant,nets", [("fixed", 114), ("tunable", 174)])
def test_full_qf36_compiler_presets(qfoundry, variant, nets):
    from edaq.qf36 import build_qf36_variant

    design = build_qf36_variant(variant, pdk=qfoundry)
    assert len(design.connectivity.nets) == nets
    assert len(design.connectivity.capacitive_links) == 120
    assert design.metadata["verification"]["geometry_passed"]
    if variant == "fixed":
        assert len(design.metadata["ground_bumps_um"]) == 125
        assert any(
            c["name"] == "registered_ground_bump_coverage_and_clearance" and c["passed"]
            for c in design.metadata["verification"]["checks"]
        )
