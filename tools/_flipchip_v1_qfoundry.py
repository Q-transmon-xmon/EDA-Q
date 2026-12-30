"""Use the two capacitor islands of a generated QFoundry Transmon PCell."""

import hashlib
from functools import partial
from pathlib import Path

import klayout.db as kdb

from edaq.pdk.providers import QFoundryProvider
from tools._flipchip_v1_islands import source_sha, write_template


def _electrodes(catalog, width, height, gap, template):
    options = {
        "island_width": width,
        "island_height": height,
        "island_gap": gap,
        "corner_radius": 12.0,
        "transmon_span": 300.0,
        "coupler_inclusion": 190.0,
        "coupler_angle": 50.0,
        "add_junction_leads": False,
        "flux_input_side": "none",
        "readout_islands": "none",
    }
    native = catalog.create("qfoundry.qubits.Transmon", **options)
    if native.layout.dbu != 0.001:
        raise ValueError(f"{template}: incompatible native grid")
    # Each positive island is a whole connected polygon. Omit the separate
    # radial fingers/CPW ends, which terminate on native coplanar ports.
    metal = kdb.Region(native.cell.shapes(native.layout.find_layer(1, 1))).merged()
    electrodes = []
    for sign, side in [(1, "upper"), (-1, "lower")]:
        ys = sorted([sign * gap / 2, sign * (gap / 2 + height)])
        extent = kdb.DBox(-width / 2, ys[0], width / 2, ys[1]).to_itype(native.layout.dbu)
        pads = [polygon for polygon in metal.each() if polygon.bbox() == extent]
        if len(pads) != 1:
            raise ValueError(f"{template}: could not isolate the {side} native pad on 1/1")
        electrodes.append(
            (
                kdb.Region(pads[0]),
                {
                    "identifier": native.identifier,
                    "geometry_row": f"1/1 {side} connected shunt island",
                    "options": options,
                    "native_source": native.source,
                    "native_source_sha256": source_sha(native.source),
                    "native_polygon_sha256": hashlib.sha256(pads[0].to_bytes()).hexdigest(),
                    "source_cell_adaptations": native.adaptations,
                },
            )
        )
    return electrodes


def write_qfoundry_cells(pdk_root, cells_dir, *, qfoundry_path=""):
    """Write reusable OASIS templates and return internal component provenance."""
    pdk_root = Path(pdk_root).resolve()
    cells_dir = Path(cells_dir).resolve()
    if pdk_root == cells_dir or pdk_root in cells_dir.parents:
        raise ValueError("Generated templates must be written outside the source PDK")
    cells_dir.mkdir(parents=True, exist_ok=True)
    provider = QFoundryProvider(qfoundry_path)
    return {
        "variant": "qfoundry",
        "geometry_scope": "Upper and lower native slotted shunt pads of transmons and couplers",
        "process_integration": (
            "The connected islands of the native Transmon PCell supply the shunts. Flip-Chip V1 "
            "supplies contact recesses, junctions, patches, ground moats and coupling arms."
        ),
        "templates": {
            name: write_template(pdk_root, cells_dir, name, partial(_electrodes, provider.catalog))
            for name in ("transmon", "coupler")
        },
    }
