"""Exercise real KLayout units, layer comparisons and report geometry without a GUI."""

from types import SimpleNamespace

import pytest


@pytest.fixture
def klayout():
    return pytest.importorskip("klayout.db")


def test_marker_positions_require_top_cell_and_geometry(klayout, tmp_path):
    import klayout.rdb as rdb

    from edaq.desktop._mask_data import read_markers

    database = rdb.ReportDatabase("fixture")
    category = database.create_category("Rule")
    category.description = "Evidence"
    for cell_name in ("TOP", "CHILD"):
        cell = database.create_cell(cell_name)
        item = database.create_item(cell.rdb_id(), category.rdb_id())
        item.add_value(klayout.DBox(-4.125, -3, -2.125, -1))
        if cell_name == "TOP":
            text = database.create_item(cell.rdb_id(), category.rdb_id())
            text.add_value("log only")
    file = tmp_path / "test.lyrdb"
    database.save(str(file))
    rows = read_markers(file, "carrier", {"cell": "TOP", "mirror_x": True})
    assert len(rows) == 3
    assert [r["bbox"] for r in rows if "bbox" in r] == [[2.125, -3, 4.125, -1]]
    assert all(r["detail"] == "Evidence" for r in rows)


def test_both_formats_can_agree_but_differ_from_design(klayout, tmp_path):
    from edaq.desktop._mask_data import compare_layers

    class Count:
        def add(self, region, dbu):
            return region.count()

    source = tmp_path / "source"
    baseline = tmp_path / "baseline"
    spec = {"cell": "TOP", "files": {"gds": "c.gds", "oas": "c.oas"}, "mirror_x": True}
    for folder, shift in ((source, 10), (baseline, 0)):
        folder.mkdir()
        layout = klayout.Layout()
        layout.dbu = 0.001
        top = layout.create_cell("TOP")
        top.shapes(layout.layer(8, 5)).insert(klayout.Box(100, 100, 1000 + shift, 900))
        for name in spec["files"].values():
            layout.write(str(folder / name))
    issues = []
    technology = SimpleNamespace(layers={}, bonding_layers={})
    layers = compare_layers(source, baseline, {"carrier": spec}, technology, Count(), issues)
    assert len(layers) == 1 and layers[0]["different"] and not layers[0]["formats_differ"]
    assert layers[0]["pair"] == "8/5"
    assert {i["format"] for i in issues} == {"gds", "oas"}
    assert all(
        i["bbox"] == [-1.01, 0.1, -1, 0.9] and i["area_um2"] == pytest.approx(0.008) for i in issues
    )


def test_dc_issue_uses_supplied_endpoint_or_landing(klayout):
    from edaq.desktop._mask_data import _contacts

    rows = []
    _contacts(
        {
            "format": "gds",
            "issues": [
                {
                    "code": "missing_endpoint",
                    "net": "n",
                    "die": "carrier",
                    "endpoint": {"component": "Q01_XY", "position_m": [-0.003, 0.002]},
                },
                {
                    "code": "open_transition",
                    "transition": "b",
                    "errors": [{"die": "quantum"}],
                    "position_m": [0, 0],
                },
                {"code": "missing_ground", "die": "carrier"},
            ],
        },
        rows,
    )
    assert rows[0]["objects"] == ["Q01_XY"] and rows[0]["bbox"] == [-3000, 2000, -3000, 2000]
    assert rows[1]["die"] == "quantum" and rows[1]["bbox"] == [0, 0, 0, 0]
    assert "bbox" not in rows[2]
