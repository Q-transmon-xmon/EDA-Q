"""A GDS hole must survive as missing area on the same layer/datatype."""

import pytest
from shapely.geometry import box

from edaq.core.design import Design
from edaq.renderers.gds_renderer import GDSRenderer


@pytest.mark.parametrize("subtract", [False, True])
def test_gdstk_holes_survive_readback(tmp_path, subtract):
    gdstk = pytest.importorskip("gdstk")
    design = Design("HOLE_TEST")
    polygon = box(0, 0, 100e-6, 100e-6).difference(box(20e-6, 20e-6, 80e-6, 80e-6))
    design.geometry.add(0, "ring", polygon, "patch", subtract=subtract)
    path = tmp_path / "hole.gds"
    GDSRenderer(design).export(str(path))
    polygons = gdstk.read_gds(str(path)).top_level()[0].polygons
    assert {(p.layer, p.datatype) for p in polygons} == {(4, int(subtract))}
    assert sum(p.area() for p in polygons) == pytest.approx(6400)
