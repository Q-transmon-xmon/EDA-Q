from pathlib import Path

import klayout.db as kdb
import pytest

from edaq.layout.extracted_connectivity import verify_exported_connectivity
from edaq.layout.project import LayoutProject, build_layout_project

RECIPE = Path(__file__).resolve().parents[3] / "examples/projects/grid_2x3.json"


def test_native_grid(tmp_path):
    recipe = LayoutProject.load(RECIPE)
    design = recipe.make_design("qpdk")
    assert len(design.connectivity.capacitive_links) == 14
    assert not design.connectivity.validate()
    assert all(
        link.gap == pytest.approx(6e-6) for link in design.connectivity.capacitive_links.values()
    )
    report = build_layout_project(recipe, "qpdk", tmp_path)
    assert report["passed"] and report["topology_edges"] == 7
    for check in report["extracted_connectivity"]:
        assert check["passed"] and check["nets_checked"] == 13
    for ext in ("gds", "oas"):
        layout = kdb.Layout()
        layout.read(str(tmp_path / f"layout.{ext}"))
        top = layout.cell("QPDK_MAIN")
        assert len(list(top.each_inst())) == 13
        for pair in ((1, 0), (1, 1), (20, 0)):
            assert not kdb.Region(top.begin_shapes_rec(layout.layer(*pair))).is_empty()
    # Electrically bridge the native capacitive gap in the exported GDS.
    layout = kdb.Layout()
    filename = tmp_path / "layout.gds"
    layout.read(str(filename))
    link = next(iter(design.connectivity.capacitive_links.values()))

    def point(endpoint):
        port = design.get_component(endpoint.component).get_terminal(endpoint.terminal)
        return kdb.Point(*(round(v * 1e6 / layout.dbu) for v in port.position))

    bridge = kdb.Box(point(link.left), point(link.right)).enlarged(1000)
    layout.cell("QPDK_MAIN").shapes(layout.layer(1, 0)).insert(bridge)
    layout.write(str(filename))
    broken = verify_exported_connectivity(tmp_path, format="gds")
    assert not broken["passed"] and any(i["code"] == "short" for i in broken["issues"])
    assert verify_exported_connectivity(tmp_path, format="oas")["passed"]


def test_qpdk_rejects_diagonal_edge():
    document = LayoutProject.load(RECIPE).document
    document["topology"]["edges"].append(["Q00", "Q04"])
    with pytest.raises(ValueError, match="aligned nodes"):
        LayoutProject(document).make_design("qpdk")
