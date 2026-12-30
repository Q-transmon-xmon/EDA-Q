"""Native full-chip interfaces and deliberate physical failure injections."""

import copy
import json
from dataclasses import replace

import pytest
from shapely import affinity
from shapely.geometry import box

from edaq.pdk.metal._dependency import require_quantum_metal

try:
    require_quantum_metal()
except ImportError as exc:
    pytest.skip(str(exc), allow_module_level=True)
pytest.importorskip("klayout.db")

from edaq.electromagnetics.qualification import build_em_request, qualify_em
from edaq.interfaces.analysis import BackendUnavailable, CalculationService
from edaq.layout.metal_q36 import build_metal_q36
from edaq.pdk.metal import MetalProvider
from edaq.pdk.qualification import ProcessEvidence, qualify_process
from edaq.pdk.technology import CPWProfile, MaskLayer
from edaq.topology import custom_topology, generate_topology


@pytest.fixture(scope="module")
def small():
    return build_metal_q36(generate_topology("grid", rows=1, columns=2))


def test_real_squid_controls_tee_nodes_and_native_package(small, tmp_path):
    report = small.write(tmp_path)
    assert report["geometry_passed"], report["errors"]
    assert report["physical_grounded_terminations"] == 2
    assert report["drive_lines"] == report["flux_lines"] == 2
    assert report["physical_layers"] == [1]
    assert report["package_ports"] == 6
    assert set(report["package_side_counts"]) == {"left", "right", "top", "bottom"}
    assert report["ground_contact_plan"]["geometry_passed"]
    assert not report["ground_contact_plan"]["physical_contacts_created"]
    assert report["process_status"] == "unqualified"
    assert report["em_status"] == "backend_unavailable"
    assert all(r["passed"] for r in report["readback"])
    assert json.loads((tmp_path / "em_input.json").read_text())["model"]["technology"][
        "supported_models"
    ]
    for name in small.prototype.graph.nodes:
        assert len([r for r in small.prototype.rows[name] if r["simulation_junction"]]) == 2
        tee = "T_" + name
        assert not any(
            {(tee, "prime_start"), (tee, "second_end")}
            <= {(e.component, e.terminal) for e in net.endpoints}
            for net in small.design.connectivity.nets.values()
        )


def test_independent_checks_catch_missing_squid_electrode(small):
    name = small.prototype.graph.nodes[0]
    original = small.prototype.rows[name]
    try:
        # This reproduces a real failure: upstream explodes a disconnected
        # SQUID into multiple poly rows. Copying just its first row loses half.
        electrodes = [r for r in original if r["name"].startswith("squid_electrodes")]
        assert len(electrodes) == 2
        small.prototype.rows[name] = [r for r in original if r is not electrodes[-1]]
        assert any("SQUID aperture" in e for e in small.verify()["errors"])
    finally:
        small.prototype.rows[name] = original


def test_independent_checks_catch_open_route_and_cross_category_short(small):
    rows = small.prototype.rows
    original = copy.deepcopy(rows["D_Q00"])
    try:
        for r in rows["D_Q00"]:
            r["geometry"] = affinity.translate(r["geometry"], yoff=80e-6)
        errors = small.verify()["errors"]
        assert any("open conductor joint" in e for e in errors)
        assert any("physically disconnected" in e for e in errors)
        rows["D_Q00"] = copy.deepcopy(original)
        fx, fy = small.controls[1]["target_m"]
        rows["D_Q00"].append(
            {
                **original[0],
                "name": "injected_short",
                "subtract": False,
                "geometry": box(fx - 2e-6, fy - 80e-6, fx + 2e-6, fy + 2e-6),
            }
        )
        assert any("unintended conductor proximity" in e for e in small.verify()["errors"])
    finally:
        rows["D_Q00"] = original


def test_drive_open_and_flux_ground_are_verified_from_actual_metal(small):
    rows = small.prototype.rows
    original = rows["F_Q00"]
    try:
        end = small.design.get_component("F_Q00").get_terminal("end").position
        rows["F_Q00"] = [
            *original,
            {
                **original[0],
                "name": "injected_open",
                "subtract": True,
                "geometry": box(end[0] - 11e-6, end[1] - 1e-6, end[0] + 11e-6, end[1] + 8e-6),
            },
        ]
        assert any("physical grounded termination failed" in e for e in small.verify()["errors"])
    finally:
        rows["F_Q00"] = original


def test_sparse_user_topology_closes_unused_connectors_and_keeps_all_controls():
    graph = custom_topology(positions={"A": (0, 0), "B": (1, 0), "C": (0, 1)}, edges=[("A", "B")])
    assembly = build_metal_q36(graph)
    report = assembly.verify()
    assert report["geometry_passed"], report["errors"]
    assert report["topology_edges"] == 1
    assert report["drive_lines"] == report["flux_lines"] == 3
    assert not assembly.prototype.cells["C"].component.pins
    assert set(assembly.prototype.cells["A"].component.pins) == {"E"}


def test_process_change_requires_real_layer_and_cross_section_adapter():
    provider = MetalProvider()
    changed = {**provider.technology.cpw, "drive": CPWProfile(14e-6, 6e-6, 50e-6)}
    for tech, message in (
        (replace(provider.technology, cpw=changed), "taper"),
        (replace(provider.technology, layers={"base_metal": MaskLayer(7)}), "layer mapping"),
    ):
        with pytest.raises(ValueError, match=message):
            build_metal_q36(
                generate_topology("grid", rows=1, columns=1),
                provider=MetalProvider(technology=tech),
            )
    with pytest.raises(ValueError, match="pitch"):
        build_metal_q36(pitch=2e-3)


def test_revisioned_em_input_and_honest_missing_backend(small):
    design = small.design
    before = build_em_request(design, small.package_ports)
    after = build_em_request(
        design, small.package_ports, evidence=ProcessEvidence(source="new evidence")
    )
    assert before.identity != after.identity
    assert before.context.revision != after.context.revision
    old_plan = copy.deepcopy(design.metadata["ground_contact_plan"])
    try:
        design.metadata["ground_contact_plan"]["contacts"][0]["position_m"] = (0, 0)
        changed = build_em_request(design, small.package_ports)
        assert changed.context.revision != before.context.revision
    finally:
        design.metadata["ground_contact_plan"] = old_plan
    with pytest.raises(BackendUnavailable, match="electromagnetics.solve"):
        qualify_em(design, small.package_ports, service=CalculationService())
    assert (
        qualify_process(
            design, ProcessEvidence(stackup=({"thickness_m": 1e-7},)), geometry_passed=True
        )["status"]
        == "unqualified"
    )
    with pytest.raises(ValueError):
        qualify_process(
            design, ProcessEvidence(stackup=({"thickness_m": float("nan")},)), geometry_passed=True
        )


def test_four_side_package_manifest_direction_and_legacy_mode(small):
    original = copy.deepcopy(small.package_ports)
    try:
        top = next(p for p in small.package_ports if p["side"] == "top")
        top["side"] = "left"
        assert any("perimeter assignment" in e for e in small.verify()["errors"])
    finally:
        small.package_ports[:] = original
    old = build_metal_q36(generate_topology("grid", rows=1, columns=2), package_layout="two_sides")
    assert old.verify()["geometry_passed"]
    assert {p["side"] for p in old.package_ports} == {"left", "right"}


def test_wide_array_uses_dense_escape_pitch_instead_of_package_pitch():
    graph = generate_topology("grid", rows=1, columns=16)
    assembly = build_metal_q36(graph)
    report = assembly.verify()
    assert report["geometry_passed"], report["errors"]
    assert report["package_ports"] == 34
    assert (
        max(report["package_side_counts"].values()) - min(report["package_side_counts"].values())
        <= 1
    )
    assert assembly.design.metadata["control_lane_pitch_m"] < 210e-6
    with pytest.raises(ValueError, match="Too many controls"):
        build_metal_q36(graph, package_layout="two_sides")


@pytest.mark.slow
def test_full_q36_single_layer_signal_geometry_and_package():
    report = build_metal_q36().verify()
    assert report["geometry_passed"], report["errors"]
    assert (report["qubits"], report["topology_edges"]) == (36, 60)
    assert (
        report["drive_lines"],
        report["flux_lines"],
        report["feedlines"],
        report["package_ports"],
    ) == (36, 36, 6, 84)
    assert report["physical_grounded_terminations"] == 36
    assert report["ground_contact_plan"]["projected_ground_graph_connected"]
    assert min(report["ground_contact_plan"]["region_contact_counts"]["main"]) >= 2
    assert report["physical_layers"] == [1]
    assert report["package_side_counts"] == {"left": 21, "right": 21, "top": 21, "bottom": 21}
    assert report["fabrication_released"] is False
