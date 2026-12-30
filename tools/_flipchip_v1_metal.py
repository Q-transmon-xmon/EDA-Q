"""Fit native Metal capacitor electrodes to the Flip-Chip V1 two-junction contact stack."""

import hashlib
import os
from functools import partial
from importlib.metadata import version
from pathlib import Path

import klayout.db as kdb

from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal.runtime import MetalSession
from edaq.pdk.sqdmetal import SQDMetalProvider
from tools._flipchip_v1_islands import source_sha, write_template


def _electrodes(session, variant, width, height, gap, template):
    def um(value):
        return f"{value:g}um"

    if variant == "metal":
        # Native capsule extends half the pad height beyond either rectangular end.
        options = {
            "pad_width": um(width - height),
            "pad_height": um(height),
            "pad_gap": um(gap),
        }
        cell = session.create("metal.qubits.TransmonPocketTeeth", name=template, options=options)
        return [_native_region(cell, name, options) for name in ("pad_top", "pad_bot")]

    electrodes = []
    for sign, side in [(1, "top"), (-1, "bottom")]:
        # Two floating Xmon shunts. A broad vertical bar covers the readout pad,
        # drive end and junction contacts in the Flip-Chip V1 assembly coordinates.
        options = {
            "pos_y": um(sign * (height + gap) / 2),
            "cross_width": um(width),
            "cross_height": um(height),
            "vBar_width": um(0.8 * width),
            "hBar_width": um(0.65 * height),
        }
        cell = session.create("sqdmetal.Xmon.Xmon", name=f"{template}_{side}", options=options)
        electrodes.append(_native_region(cell, "cross", options))
    return electrodes


def _native_region(cell, name, options, dbu=0.001):
    rows = [
        r
        for r in cell.geometry()
        if r["table"] == "poly" and r["name"] == name and not r["subtract"] and not r["helper"]
    ]
    if len(rows) != 1 or rows[0]["geometry"].geom_type != "Polygon":
        raise ValueError(f"{cell.identifier}: expected one native positive polygon named {name}")
    shape = rows[0]["geometry"]
    if shape.interiors:
        raise ValueError(f"{cell.identifier}: unexpected hole in the native capacitor island")
    # MetalCell.geometry normalizes native coordinates to SI meters.
    points = [kdb.DPoint(x * 1e6, y * 1e6) for x, y in shape.exterior.coords]
    native = kdb.Region(kdb.DPolygon(points).to_itype(dbu))
    return native, {
        "identifier": cell.identifier,
        "instance": cell.component.name,
        "geometry_row": name,
        "options": options,
        "native_source": cell.source,
        "native_source_sha256": source_sha(cell.source),
        "native_geometry_wkb_sha256": hashlib.sha256(shape.wkb).hexdigest(),
        "pins_si": cell.ports(),
    }


def write_metal_cells(variant, pdk_root, cells_dir, *, sqdmetal_path=None):
    """Write reusable transmon/coupler OASIS templates and return JSON-compatible provenance."""
    pdk_root = Path(pdk_root).resolve()
    cells_dir = Path(cells_dir).resolve()
    if pdk_root == cells_dir or pdk_root in cells_dir.parents:
        raise ValueError("Generated templates must be written outside the source PDK")
    if variant == "metal":
        provider = MetalProvider()
    elif variant == "sqdmetal":
        checkout = Path(__file__).resolve().parents[2] / "SQDMetal-main" / "SQDMetal-main"
        selected = sqdmetal_path or os.environ.get("EDAQ_SQDMETAL_SOURCE")
        provider = SQDMetalProvider(selected or (checkout if checkout.is_dir() else ""))
    else:
        raise ValueError(f"Unknown Metal family {variant!r}")
    session = MetalSession(provider.catalog)
    cells_dir.mkdir(parents=True, exist_ok=True)
    return {
        "variant": variant,
        "metal_version": version("quantum-metal"),
        "geometry_scope": "Upper and lower shunt electrodes of both transmons and couplers",
        "process_integration": (
            "Flip-Chip V1 contact recesses, junctions, patches, ground moats and coupling arms. "
            "Only the named positive QGeometry polygons are transferred."
        ),
        "templates": {
            name: write_template(pdk_root, cells_dir, name, partial(_electrodes, session, variant))
            for name in ("transmon", "coupler")
        },
    }
