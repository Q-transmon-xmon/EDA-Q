"""Exercise the metadata boundary between a separately packaged backend and a recipe."""

import json
from pathlib import Path

import pytest

from edaq.core import Component, Design
from edaq.layout.project import LayoutProject, build_layout_project
from edaq.pdk.registry import ProjectBackend, get_project_backend, project_backend_names
from edaq.pdk.technology import MaskLayer, ProcessRules, Technology


class _Provider:
    def __init__(self, path):
        self.root = Path(path)
        self.technology = Technology(
            "registry_test", ProcessRules(), {}, {"base_metal": MaskLayer(7)}
        )

    def provenance(self):
        return {"provider": "registry_test", "root": str(self.root), "resources_sha256": {}}


class _Trace(Component):
    def make(self):
        self.add_terminal("left", (-10e-6, 0), 180)
        self.add_terminal("right", (10e-6, 0), 0)

    def get_contact_points(self):
        return {name: terminal.position for name, terminal in self.terminals.items()}


def _validate(spec, graph, schema_version):
    if spec.keys() - {"backend", "trace_width_nm", "pdk_revision"} or spec["trace_width_nm"] <= 0:
        raise ValueError("Invalid registry-test trace")


def _export(name, graph, spec, provider, output):
    design = Design(name=name, pdk=provider)
    design.add_component(_Trace, "line")
    design.add_net("signal", "feedline", [("line", "left"), ("line", "right")], chip="main")
    if output is None:
        return design, {}
    import klayout.db as kdb

    mask = kdb.Layout()
    mask.dbu = 0.001
    cell = mask.create_cell(name)
    width = spec["trace_width_nm"]
    cell.shapes(mask.layer(7, 0)).insert(kdb.Box(-20000, -width // 2, 20000, width // 2))
    files = {fmt: f"trace.{fmt}" for fmt in ("gds", "oas")}
    for filename in files.values():
        mask.write(str(output / filename))
    return design, {
        "main": {
            "cell": name,
            "files": files,
            "size_m": design.chip_size,
            "positive_layers": [[7, 0]],
            "negative_layers": [],
        }
    }


def _drc(layout_path, report_path, *, pdk_path, executable, cell, size_m):
    assert layout_path.name == "trace.oas" and layout_path.is_file()
    assert report_path.name == "main.lyrdb" and executable == "test-deck"
    assert pdk_path.name == "pdk" and cell == "trace" and len(size_m) == 2
    return {"passed": True, "status": "clean", "violations": 0}


_ADAPTER = ProjectBackend(provider=_Provider, validate=_validate, export=_export, run_drc=_drc)


def _dist_info(root, entries):
    info = root / "edaq_registry_fixture-1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: edaq-registry-fixture\nVersion: 1\n")
    (info / "entry_points.txt").write_text("[edaq.project_backends]\n" + entries)


def test_installed_recipe_exports_both_formats_and_calls_its_own_drc(tmp_path, monkeypatch):
    pytest.importorskip("klayout.db")
    _dist_info(tmp_path, f"registry_fixture = {__name__}:_ADAPTER\nunused = nonexistent_pdk:api\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert {"registry_fixture", "unused", "qfoundry", "kqcircuits", "metal"} <= set(
        project_backend_names()
    )
    recipe = {
        "name": "trace",
        "schema_version": 2,
        "topology": {"positions": {"wire": [0, 0]}, "edges": []},
        "profiles": {"custom": {"backend": "registry_fixture", "trace_width_nm": 2000}},
    }
    project = LayoutProject(recipe)
    assert project.make_design("custom", pdk_path=tmp_path / "pdk").get_component("line")
    out = tmp_path / "out"
    report = build_layout_project(
        project, "custom", out, pdk_path=tmp_path / "pdk", drc_executable="test-deck"
    )
    assert report["passed"] and report["process_drc"]["main"]["status"] == "clean"
    assert {c["format"] for c in report["extracted_connectivity"] if c["passed"]} == {"gds", "oas"}
    assert (
        LayoutProject.load(out / "project.lock.json").document["profiles"]["custom"]["pdk_revision"]
        == report["pdk_revision"]
    )
    recipe["profiles"]["custom"]["invalid"] = 3
    with pytest.raises(ValueError, match="Invalid registry-test"):
        LayoutProject(recipe)


def test_ambiguous_or_malformed_entries_are_rejected_on_selection(tmp_path, monkeypatch):
    _dist_info(tmp_path, f"metal = missing:module\nwrong = {__name__}:_Provider\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ValueError, match="Multiple project backends"):
        get_project_backend("metal")
    with pytest.raises(TypeError, match="ProjectBackend instance"):
        get_project_backend("wrong")
    with pytest.raises(ValueError, match="Unknown project backend"):
        get_project_backend("not_installed")


def test_builtin_schema_versions_remain_distinct():
    recipe = {
        "name": "trace",
        "schema_version": 1,
        "topology": {"positions": {"a": [0, 0]}, "edges": []},
        "profiles": {
            "metal": {
                "backend": "metal",
                "model": "metal.qubits.TransmonPocket6",
                "strategy": "grid",
                "pitch_m": 0.003,
            }
        },
    }
    with pytest.raises(ValueError, match="strategy"):
        LayoutProject(recipe)
    recipe["schema_version"] = 2
    LayoutProject(recipe)


def test_optional_profile_and_nested_overlays_do_not_require_its_plugin():
    document = {
        "name": "portable",
        "schema_version": 2,
        "topology": {"nodes": ["A", "B"], "edges": [["A", "B"]]},
        "profiles": {
            "foundry": {
                "backend": "qfoundry",
                "pitch_m": 0.003,
                "model": "qfoundry.fixed_qubit",
                "coupler": "floating_bridge",
                "routing": {"package_layout": "four_sides"},
                "pdk_revision": "locked",
            },
            "optional": {"backend": "fixture_not_installed"},
        },
    }
    project = LayoutProject(document)
    derived = project.with_profile_overlay("foundry", {"routing": {"lane_pitch": 80e-6}})
    expected = derived.document["profiles"]["foundry"]
    assert expected["routing"] == {"package_layout": "four_sides", "lane_pitch": 80e-6}
    assert expected["pdk_revision"] == "locked"
    assert project.document == document
    with pytest.raises(ValueError, match="fixture_not_installed"):
        derived.make_design("optional")


@pytest.mark.parametrize("status", ["violations", "backend_error"])
def test_drc_failure_preserves_export_and_fails_the_requested_build(tmp_path, monkeypatch, status):
    pytest.importorskip("klayout.db")
    _dist_info(tmp_path, f"registry_fixture = {__name__}:_ADAPTER\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    adapter = get_project_backend("registry_fixture")
    monkeypatch.setattr(
        "edaq.layout.project.get_project_backend",
        lambda name: ProjectBackend(
            adapter.provider,
            adapter.export,
            adapter.validate,
            lambda *args, **kwargs: {"passed": False, "status": status},
        ),
    )
    project = LayoutProject(
        {
            "name": "trace",
            "schema_version": 2,
            "topology": {"nodes": ["wire"], "edges": []},
            "profiles": {"custom": {"backend": "registry_fixture", "trace_width_nm": 2000}},
        }
    )
    output = tmp_path / "out"
    with pytest.raises(ValueError, match=f"drc_{status}"):
        build_layout_project(project, "custom", output, pdk_path=tmp_path, drc_executable="deck")
    report = json.loads((output / "project-report.json").read_bytes())
    assert report["connectivity_passed"] and not report["passed"]
    assert report["drc_status"] == status
    assert (output / "connectivity-check.json").exists() and (output / "trace.oas").exists()
