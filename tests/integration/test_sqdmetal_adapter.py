"""Run a source-backed SQDMetal component through the shared Metal geometry adapter."""

import json

import pytest
from shapely import from_wkb

from edaq.pdk.metal._dependency import require_quantum_metal
from edaq.pdk.sqdmetal import SQDMetalProvider


def test_native_sqdmetal_xmon_si_snapshot_and_mask_readback(tmp_path):
    try:
        require_quantum_metal()
    except ImportError as exc:
        pytest.skip(str(exc))
    pytest.importorskip("klayout.db")
    from edaq.interfaces.analysis import layout_snapshot
    from edaq.layout.metal_composition import MetalLayout
    from edaq.pdk.metal.catalog import plain

    try:
        provider = SQDMetalProvider()
    except FileNotFoundError as exc:
        pytest.skip(str(exc))

    model = "sqdmetal.Xmon.Xmon"
    assert model in provider.catalog.elements
    assert "metal.terminations.LaunchpadWirebond" in provider.catalog.elements
    assert "cross_width" in provider.catalog.parameters(model)
    layout = MetalLayout(provider)
    cell = layout.add(model, "xmon", options={"cross_width": "150um"})
    design = layout.to_design()
    assert set(design.get_component("xmon").terminals) == {"up", "down", "left", "right"}

    output = tmp_path / "geometry.json"
    output.write_text(json.dumps(plain(layout_snapshot(design))), encoding="utf-8")
    snapshot = json.loads(output.read_text(encoding="utf-8"))
    assert snapshot["coordinate_unit"] == "m"
    assert snapshot["provenance"]["additional_sources_sha256"]["sqdmetal"]["SQDMetal/Comps/Xmon.py"]
    assert {row["subtract"] for row in snapshot["geometry"]} == {True, False}
    conductor = next(row for row in snapshot["geometry"] if not row["subtract"])
    xmin, _, xmax, _ = from_wkb(bytes.fromhex(conductor["wkb"])).bounds
    assert xmax - xmin == pytest.approx(150e-6)

    for ext in ("gds", "oas"):
        result = cell.write(tmp_path / f"xmon.{ext}")
        assert result["passed"]
        assert result["layers_checked"] == 2
