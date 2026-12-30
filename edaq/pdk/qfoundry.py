"""QFoundry PCell boundary: PDK micrometres to EDA-Q metres.

Only PDK modules are imported. No scpd design, mask or cached geometry is
used by the component library. KLayout preserves PDK rounding/Boolean rules.
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

import klayout.db as kdb
from shapely.geometry import MultiPolygon, Polygon

DBU = 0.001
GRID_M = 1e-9


def pdk_root(path: str = "") -> Path:
    supplied = path or os.environ.get("EDAQ_QFOUNDRY_PDK") or ""
    candidates = (
        [Path(supplied)]
        if supplied
        else [
            Path.cwd() / "PDK_QFoundry-main",
            Path(__file__).resolve().parents[3] / "PDK_QFoundry-main",
            Path(__file__).resolve().parents[3] / "PDK_QFoundry-main/PDK_QFoundry-main",
        ]
    )
    for candidate in candidates:
        if (candidate / "qfoundry/tech/pymacros/qfoundry/junctions/Manhattan.py").is_file():
            return candidate.resolve()
    raise FileNotFoundError("Set EDAQ_QFOUNDRY_PDK to the supplied PDK_QFoundry-main directory")


def _modules(path: str):
    root = pdk_root(path)
    from .kqcircuits.catalog import _load_kqcircuits

    _load_kqcircuits()
    macros = str(root / "qfoundry/tech/pymacros")
    if macros not in sys.path:
        sys.path.insert(0, macros)
    utils = importlib.import_module("qfoundry.junctions.utils")
    utils_file = getattr(utils, "__file__", None)
    if not isinstance(utils_file, str) or root not in Path(utils_file).resolve().parents:
        raise RuntimeError(f"A different QFoundry PDK is loaded: {utils.__file__}")
    return utils, importlib.import_module("qfoundry.junctions.Manhattan").Manhattan


def box(x1, y1, x2, y2):
    return kdb.Region(kdb.DBox(x1, y1, x2, y2).to_itype(DBU))


def move(region, x, y):
    return region.transformed(kdb.Trans(round(x / DBU), round(y / DBU)))


def to_shapely(region):
    polygons = []
    for polygon in region.each():
        hull = [(p.x * GRID_M, p.y * GRID_M) for p in polygon.each_point_hull()]
        holes = [
            [(p.x * GRID_M, p.y * GRID_M) for p in polygon.each_point_hole(i)]
            for i in range(polygon.holes())
        ]
        polygons.append(Polygon(hull, holes))
    return polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)


def to_region(geometry):
    result = kdb.Region()
    if geometry.is_empty:
        return result
    for polygon in [geometry] if geometry.geom_type == "Polygon" else geometry.geoms:

        def points(ring):
            return [kdb.Point(round(x / GRID_M), round(y / GRID_M)) for x, y in ring.coords[:-1]]

        native = kdb.Polygon(points(polygon.exterior))
        for ring in polygon.interiors:
            native.insert_hole(points(ring))
        result.insert(native)
    return result.merged()


@dataclass
class Junction:
    metal: kdb.Region
    cut: kdb.Region
    patch: kdb.Region
    electrodes: tuple[kdb.Region, kdb.Region]
    overlap: kdb.Region


@lru_cache(maxsize=32)
def junction_template(width_um: float, path: str = "", cap_gap_um: float = 40.0) -> Junction:
    utils, cls = _modules(path)
    layout = kdb.Layout()
    layout.dbu = DBU
    layout.register_pcell("Manhattan", cls())
    cell = layout.create_cell(
        "Manhattan",
        {
            "junction_width_t": width_um,
            "junction_width_b": width_um,
            "cap_gap": cap_gap_um,
            "conn_width": 6.0,
            "conn_height": 20.0,
            "finger_size": 10.0,
            "draw_cap": False,
            "draw_patch": True,
            "patch_scratch": False,
            "patch_layer": kdb.LayerInfo(4, 0),
            "patch_gap": 6.0,
            "patch_clearance": 8.0,
            "label": "",
        },
    )
    shapes = list(cell.shapes(layout.layer(2, 0)).each())
    fingers = utils.draw_junction(
        angle=0,
        inner_angle=90,
        junction_width_b=width_um,
        junction_width_t=width_um,
        finger_size=10,
        mirror_offset=False,
        offset_compensation=0,
        finger_overshoot=2,
        finger_overlap=1,
        dbu=DBU,
    )
    leads = sorted(shapes[1:], key=lambda shape: shape.bbox().center().y)
    top = (kdb.Region(fingers[0]) + kdb.Region(leads[1].polygon)).merged()
    bottom = (kdb.Region(fingers[1]) + kdb.Region(leads[0].polygon)).merged()
    metal = kdb.Region(cell.begin_shapes_rec(layout.layer(2, 0))).merged()
    if not ((top + bottom).merged() ^ metal).is_empty():
        raise ValueError("Electrode decomposition differs from the Manhattan PCell")
    return Junction(
        metal,
        kdb.Region(cell.begin_shapes_rec(layout.layer(1, 0))).merged(),
        kdb.Region(cell.begin_shapes_rec(layout.layer(4, 0))).merged(),
        (top, bottom),
        (top & bottom).merged(),
    )


@lru_cache(maxsize=32)
def capacitor_islands(width_um, height_um, gap_um, path=""):
    utils, _ = _modules(path)
    return tuple(
        kdb.Region(polygon) for polygon in utils.draw_pad(width_um, height_um, gap_um, DBU)
    )


@lru_cache(maxsize=8)
def cpw_parameters(path=""):
    tree = ElementTree.parse(pdk_root(path) / "qfoundry/tech/waveguides.xml")
    result = {}
    for item in tree.findall(".//cpw"):
        trace_width = item.find("trace_width")
        gap_width = item.find("gap_width")
        bend_radius = item.find("bend_radius")
        if trace_width is None or gap_width is None or bend_radius is None:
            raise ValueError(f"Incomplete CPW definition {item.attrib.get('name', '<unnamed>')!r}")
        result[item.attrib["name"]] = {
            "width": float(trace_width.attrib["value"]),
            "gap": float(gap_width.attrib["value"]),
            "radius": float(bend_radius.attrib["min"]),
        }
    return result
