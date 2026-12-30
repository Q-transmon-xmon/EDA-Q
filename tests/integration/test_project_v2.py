"""Regress portable projects, native constraints and physical interlayer contacts."""

import json
import math
import os
from pathlib import Path

import pytest

from edaq.core import Design
from edaq.core.connectivity import Endpoint
from edaq.interfaces import ConnectionPlan, PortBinding
from edaq.layout.extracted_connectivity import verify_exported_connectivity
from edaq.layout.project import LayoutProject, build_layout_project
from edaq.pdk.metal._dependency import require_quantum_metal

kdb = pytest.importorskip("klayout.db")

PROJECTS = Path(__file__).resolve().parents[2] / "examples/projects"


def _export(tmp_path, *, altered=False, across_dies=False):
    mask = kdb.Layout()
    mask.dbu = 0.001
    main, back = mask.create_cell("FRONT"), mask.create_cell("BACK")
    die = {
        "files": {"gds": "chip.gds", "oas": "chip.oas"},
        "size_m": [1e-3, 1e-3],
        "cell": "FRONT",
        "mirror_x": False,
    }
    dies = {"front": die}
    electrode = kdb.Box(10000, -10000, 90000, 10000)
    main.shapes(mask.layer(1, 0)).insert(electrode)
    second = back if across_dies else main
    second.shapes(mask.layer(2, 0)).insert(
        electrode.transformed(kdb.Trans(kdb.Trans.M90)) if across_dies else electrode
    )
    cut = kdb.Box(48000, -3000, 52000, 3000)
    layer = [31, 0] if not across_dies else [21, 2]
    first_contact, second_contact = layer, layer
    main.shapes(mask.layer(*layer)).insert(cut)
    if across_dies:
        second_contact = [21, 1]
        second.shapes(mask.layer(21, int(altered) + 1)).insert(
            cut.transformed(kdb.Trans(kdb.Trans.M90))
        )
    elif altered:
        main.shapes(mask.layer(*layer)).clear()
        main.shapes(mask.layer(31, 1)).insert(cut)
    plane = lambda pair: {"positive_layers": [pair], "negative_layers": []}  # noqa: E731
    if across_dies:
        die["planes"] = {"top": plane([1, 0])}
        dies["back"] = {
            **die,
            "cell": "BACK",
            "mirror_x": True,
            "planes": {"bottom": plane([2, 0])},
        }
    else:
        die["planes"] = {"top": plane([1, 0]), "bottom": plane([2, 0])}
    other = "back" if across_dies else "front"
    manifest = {
        "schema_version": 2,
        "dies": dies,
        "nets": [
            {
                "name": "link",
                "grounded": False,
                "endpoints": [
                    {"die": "front", "plane": "top", "position_m": [30e-6, 0]},
                    {"die": other, "plane": "bottom", "position_m": [70e-6, 0]},
                ],
            }
        ],
        "transitions": [
            {
                "name": "join",
                "position_m": [50e-6, 0],
                "kind": "bump" if across_dies else "via",
                "landings": [
                    {"die": "front", "plane": "top", "masks": [first_contact]},
                    {"die": other, "plane": "bottom", "masks": [second_contact]},
                ],
            }
        ],
    }
    (tmp_path / "connectivity-check.json").write_text(json.dumps(manifest), encoding="utf-8")
    for ext in ("gds", "oas"):
        mask.write(str(tmp_path / f"chip.{ext}"))


@pytest.mark.parametrize("across_dies", [False, True])
def test_via_and_mirrored_bump_require_actual_landing_layers(tmp_path, across_dies):
    _export(tmp_path, across_dies=across_dies)
    for ext in ("gds", "oas"):
        report = verify_exported_connectivity(tmp_path, format=ext)
        assert report["passed"], report["issues"]
        assert report["connected_transitions"] == 1
    _export(tmp_path, altered=True, across_dies=across_dies)
    for ext in ("gds", "oas"):
        failures = verify_exported_connectivity(tmp_path, format=ext)["issues"]
        assert {issue["code"] for issue in failures} == {"open_transition", "open_net"}
        assert failures[0]["transition"] == "join"
        assert failures[0]["position_m"] == [50e-6, 0]


def test_real_qfoundry_drc_reports_narrow_metal(tmp_path):
    executable = os.environ.get("EDAQ_KLAYOUT_EXECUTABLE")
    if not executable:
        pytest.skip("Set EDAQ_KLAYOUT_EXECUTABLE for the native DRC integration")
    from edaq.pdk.drc import run_qfoundry_drc
    from edaq.pdk.qfoundry import pdk_root

    layout = kdb.Layout()
    layout.dbu = 0.001
    cell = layout.create_cell("DRC")
    # Negative metal mask over the die, leaving one narrow aluminum stripe.
    floor = kdb.Region(kdb.Box(-100000, -100000, 100000, 100000))
    cut = floor - kdb.Region(kdb.Box(-500, -40000, 500, 40000))
    cell.shapes(layout.layer(1, 0)).insert(cut)
    layout.write(str(tmp_path / "input.oas"))
    result = run_qfoundry_drc(
        tmp_path / "input.oas",
        tmp_path / "drc.lyrdb",
        pdk_path=pdk_root(),
        executable=executable,
        cell="DRC",
        size_m=(200e-6, 200e-6),
    )
    assert result["status"] == "violations", result
    assert result["violations"] > 0
    assert "wg width" in (tmp_path / "drc.lyrdb").read_text(encoding="utf-8")


def _metal_layout():
    try:
        require_quantum_metal()
    except ImportError as exc:
        pytest.skip(str(exc))
    from edaq.layout.metal_composition import MetalLayout

    layout = MetalLayout(chip_size=(8e-3, 8e-3))
    for name, x, y, angle in (
        ("A", -2e-3, -1e-3, 0),
        ("B", 2e-3, -1e-3, 180),
        ("C", -2e-3, 1e-3, 0),
        ("D", 2e-3, 1e-3, 180),
    ):
        layout.add(
            "metal.terminations.LaunchpadWirebond",
            name,
            options={"pos_x": f"{x}m", "pos_y": f"{y}m", "orientation": angle},
        )
    return layout


def _plan(layout, name, a, b):
    return ConnectionPlan(
        name,
        PortBinding(Endpoint(a, "tie"), "feedline", "electrical"),
        PortBinding(Endpoint(b, "tie"), "feedline", "electrical"),
        route_model=layout._route_model,
        mechanism="electrical",
    )


def test_matched_routes_locks_and_diagnostics(tmp_path):
    layout = _metal_layout()
    one, two = _plan(layout, "one", "A", "B"), _plan(layout, "two", "C", "D")
    report = layout.route_group(
        [one, two],
        matched_groups=[{"routes": ["one", "two"], "length_m": 4.7e-3, "tolerance_m": 3e-9}],
    )
    assert report["passed"], report
    assert all(math.isclose(x, 4.7e-3, abs_tol=1.5e-9) for x in report["lengths_m"].values())
    before = tuple(layout.routes)
    bad = _plan(layout, "reuse", "A", "C")
    rejected = layout.route_group([bad], markers=tmp_path / "routing.lyrdb")
    assert rejected["issues"][0]["code"] == "port_capacity"
    assert rejected["locked_routes"] == ["one", "two"]
    assert tuple(layout.routes) == before
    assert layout.verify()["geometry_passed"]
    import klayout.rdb as krdb

    markers = krdb.ReportDatabase("test")
    markers.load(str(tmp_path / "routing.lyrdb"))
    assert markers.num_items() == 1


def test_route_group_reorders_when_first_route_blocks_pin_access():
    try:
        require_quantum_metal()
    except ImportError as exc:
        pytest.skip(str(exc))
    from edaq.layout.metal_composition import MetalLayout

    layout = MetalLayout(chip_size=(8e-3, 8e-3))
    for name, x, y, angle in (
        ("A", -2, 0, 0),
        ("B", 2, 0, 180),
        ("C", 0, -0.105, 90),
        ("D", 0, 0.9, 270),
    ):
        layout.add(
            "metal.terminations.LaunchpadWirebond",
            name,
            options={"pos_x": f"{x}mm", "pos_y": f"{y}mm", "orientation": angle},
        )
    plans = [_plan(layout, "h", "A", "B"), _plan(layout, "v", "C", "D")]
    first = layout.route_group(plans, max_attempts=1)
    assert not first["passed"] and not layout.routes
    assert first["issues"][0]["code"] == "blocked_access"
    assert first["issues"][0]["blocking_components"] == ["h"]
    report = layout.route_group(plans, max_attempts=2)
    assert report["passed"] and len(report["attempts"]) == 2, report
    assert report["attempts"][1]["order"] == ("v", "h")
    assert layout.verify()["geometry_passed"]


def test_fixed_route_and_keepout_are_enforced_atomically():
    layout = _metal_layout()
    one = _plan(layout, "first", "A", "B")
    assert layout.route_group([one])["passed"]
    points = layout.routes[0]["points_m"]
    # Sample the geometry without removing the already committed route.
    assert layout.to_design().get_component("first") is not None
    fixed = _metal_layout()
    assert fixed.route_group([one], constraints={"first": {"fixed_points_m": points}})["passed"]
    assert fixed.routes[0]["points_m"] == points
    other = _metal_layout()
    failed = other.route_group(
        [one],
        constraints={"first": {"waypoints_m": [(0, -1e-3)]}},
        keepouts=[{"name": "moat", "bounds_m": [-1e-4, -2e-3, 1e-4, 0]}],
    )
    assert not failed["passed"]
    assert not other.routes
    assert "first" not in other.cells
    assert math.isclose(points[0][1], points[-1][1], abs_tol=1e-9)


def test_project_schema_and_portable_design_rebuild(tmp_path):
    try:
        require_quantum_metal()
    except ImportError as exc:
        pytest.skip(str(exc))
    old = LayoutProject.load(PROJECTS / "grid_2x3.json").document
    document = {**old, "schema_version": 2, "profiles": {"metal": old["profiles"]["metal"]}}
    document["profiles"]["metal"]["devices"]["Q00"] = "metal.qubits.TransmonCross"
    project = LayoutProject(document)
    original = project.make_design("metal")
    saved = tmp_path / "design.json"
    original.save(str(saved))
    loaded = Design.load(str(saved))
    expected = {(k, v.endpoints) for k, v in original.connectivity.nets.items()}
    assert expected == {(k, v.endpoints) for k, v in loaded.connectivity.nets.items()}
    project.save(tmp_path / "project.json")
    assert LayoutProject.load(tmp_path / "project.json").document == project.document


def test_hex_project_routes_native_noncardinal_edges(tmp_path):
    from edaq.pdk.kqcircuits.catalog import _root

    try:
        _root()
    except FileNotFoundError:
        pytest.skip("KQCircuits source or package is required")
    source = LayoutProject.load(PROJECTS / "hex_ports.json")
    report = build_layout_project(source, "kqcircuits", tmp_path)
    assert (report["nodes"], report["topology_edges"]) == (6, 6)
    assert all(c["nets_checked"] == 6 for c in report["extracted_connectivity"])
