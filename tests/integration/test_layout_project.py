"""Build the same logical project with each native backend and check real exports."""

import json
from importlib.util import find_spec
from pathlib import Path

import pytest

from edaq.layout.extracted_connectivity import verify_exported_connectivity
from edaq.layout.project import LayoutProject, build_layout_project
from edaq.pdk.metal._dependency import require_quantum_metal

RECIPE = Path(__file__).resolve().parents[2] / "examples/projects/grid_2x3.json"


@pytest.fixture(
    scope="module",
    params=[("qfoundry", 20), ("qfoundry_geosynth", 20), ("metal", 14), ("kqcircuits", 7)],
)
def exported_project(request, tmp_path_factory):
    pytest.importorskip("klayout.db")
    profile, expected_nets = request.param
    if profile == "metal":
        try:
            require_quantum_metal()
        except ImportError as exc:
            pytest.skip(str(exc))
    elif profile.startswith("qfoundry"):
        from edaq.pdk.qfoundry import pdk_root

        try:
            pdk_root()
        except FileNotFoundError:
            pytest.skip("Set EDAQ_QFOUNDRY_PDK to exercise the QFoundry profile")
    elif find_spec("kqcircuits") is None:
        from edaq.pdk.kqcircuits.catalog import _root

        try:
            _root()
        except FileNotFoundError:
            pytest.skip("Install KQCircuits to exercise the KQCircuits profile")
    output = tmp_path_factory.mktemp(profile)
    report = build_layout_project(RECIPE, profile, output)
    return output, report, expected_nets


def test_shared_project_build_and_independent_readback(exported_project):
    output, report, expected_nets = exported_project
    assert report["status"] == "verified"
    assert (report["nodes"], report["topology_edges"]) == (6, 7)
    assert json.loads((output / "project.json").read_text()) == json.loads(RECIPE.read_text())
    assert json.loads((output / "project-report.json").read_text()) == report
    if report["profile"] == "qfoundry_geosynth":
        data = json.loads((output / "design.json").read_text())
        metadata = data["metadata"]
        assert metadata["router"] == "edaq.layout.routing.route_geosynth"
        methods = metadata["geosynth"]["methods"]
        assert sum(methods.values()) == 12
        assert methods["bisector_template"] > 0
        assert any(
            result.get("geometry_revised") for result in metadata["geosynth"]["controls"].values()
        )
        assert json.loads((output / "verification.json").read_text())["geometry_passed"]
    for ext, check in zip(("gds", "oas"), report["extracted_connectivity"], strict=True):
        assert check == verify_exported_connectivity(output, format=ext)
        assert check["passed"], check["issues"]
        assert check["nets_checked"] == expected_nets


def test_single_horizontal_tunable_bridge_adds_a_verified_flux_network(tmp_path):
    pytest.importorskip("klayout.db")
    from edaq.pdk.qfoundry import pdk_root

    try:
        pdk_root()
    except FileNotFoundError:
        pytest.skip("Set EDAQ_QFOUNDRY_PDK to exercise the QFoundry profile")
    project = LayoutProject.load(RECIPE).with_profile_overlay(
        "qfoundry", {"couplings": [{"edge": ["Q00", "Q01"], "model": "squid_bridge"}]}
    )
    report = build_layout_project(project, "qfoundry", tmp_path)
    assert report["status"] == "verified"
    assert [check["nets_checked"] for check in report["extracted_connectivity"]] == [21, 21]


@pytest.fixture(scope="module")
def metal_export(tmp_path_factory):
    pytest.importorskip("klayout.db")
    try:
        require_quantum_metal()
    except ImportError as exc:
        pytest.skip(str(exc))
    output = tmp_path_factory.mktemp("metal_faults")
    report = build_layout_project(RECIPE, "metal", output)
    assert json.loads((output / "connectivity.json").read_text())["field_links"]
    return output, report


def test_project_revision_pin_and_repeat_geometry(metal_export, tmp_path):
    import klayout.db as kdb

    original, report = metal_export
    recipe = json.loads(RECIPE.read_text())
    recipe["profiles"]["metal"]["pdk_revision"] = report["pdk_revision"]
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe))
    output = tmp_path / "build"
    pinned = build_layout_project(path, "metal", output)
    assert pinned["pdk_revision"] == report["pdk_revision"]
    assert pinned["project_revision"] != report["project_revision"]
    assert (output / "connectivity-check.json").read_bytes() == (
        original / "connectivity-check.json"
    ).read_bytes()

    before, after = kdb.Layout(), kdb.Layout()
    before.read(str(original / "layout.gds"))
    after.read(str(output / "layout.gds"))
    assert before.dbu == after.dbu
    keys = {(i.layer, i.datatype) for i in before.layer_infos()}
    assert keys == {(i.layer, i.datatype) for i in after.layer_infos()}
    for die in ("main", "carrier"):
        for pair in keys:
            left, right = (
                kdb.Region(layout.cell(die).begin_shapes_rec(layout.layer(*pair))).merged()
                for layout in (before, after)
            )
            assert (left ^ right).is_empty(), (die, pair)

    recipe["profiles"]["metal"]["pdk_revision"] = "0" * 64
    path.write_text(json.dumps(recipe))
    with pytest.raises(ValueError, match="PDK revision mismatch"):
        build_layout_project(path, "metal", output)
    failed = json.loads((output / "project-report.json").read_text())
    assert not failed["passed"]
    assert failed["status"] == "build_failed"
    assert not (output / "connectivity-check.json").exists()


@pytest.mark.parametrize("fault", ["open_net", "short"])
def test_report_detects_mask_only_connectivity_faults(metal_export, tmp_path, fault):
    import klayout.db as kdb

    original, _ = metal_export
    manifest = (original / "connectivity-check.json").read_bytes()
    (tmp_path / "connectivity-check.json").write_bytes(manifest)
    layout = kdb.Layout()
    layout.read(str(original / "layout.gds"))
    cell = layout.cell("main")
    layer = layout.layer(1, 0)
    nets = {net["name"]: net for net in json.loads(manifest)["nets"]}

    def anchor(net, component, terminal):
        endpoint = next(
            e
            for e in nets[net]["endpoints"]
            if (e["component"], e["terminal"]) == (component, terminal)
        )
        return tuple(round(v * 1e6 / layout.dbu) for v in endpoint["position_m"])

    if fault == "open_net":
        a, b = (anchor("L000a", "L000a", terminal) for terminal in ("start", "end"))
        x = (a[0] + b[0]) // 2
        cut = kdb.Box(x - 2000, min(a[1], b[1]) - 20000, x + 2000, max(a[1], b[1]) + 20000)
        metal = kdb.Region(cell.begin_shapes_rec(layer)) - kdb.Region(cut)
        cell.shapes(layer).clear()
        cell.shapes(layer).insert(metal)
    else:
        a = anchor("L000a", "C000", "north_end")
        b = anchor("L000b", "C000", "south_end")
        assert a[1] == b[1]
        cell.shapes(layer).insert(kdb.Box(a[0], a[1] - 1000, b[0], b[1] + 1000))

    layout.write(str(tmp_path / "layout.gds"))
    result = verify_exported_connectivity(tmp_path)
    assert not result["passed"]
    issue = next(i for i in result["issues"] if i["code"] == fault)
    assert issue["die"] == "main"
    assert issue["file"] == "layout.gds"
    if fault == "open_net":
        assert issue["net"] == "L000a"
    else:
        assert issue["nets"] == ["L000a", "L000b"]
    assert all(len(e["position_m"]) == 2 for e in issue["endpoints"])
