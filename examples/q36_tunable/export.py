# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Export physical masks, registered bump proposals, and circuit records."""

from __future__ import annotations

import csv
import itertools
import json
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import klayout.db as kdb

from edaq.packaging import disk
from edaq.pdk.qfoundry import DBU, box

from .layout import floor

if TYPE_CHECKING:
    from .model import Study


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def fracture_mask(region: kdb.Region, study: Study) -> kdb.Region:
    """Split a large mask along straight device edges for lossless GDS output.

    Returns:
        Non-merged polygon strips. Cuts avoid rounded corners and JJ contacts.
    """
    half = study.parameters.qubit_die / 2
    ys = sorted(
        {-half, half, *(device.y + delta for device in study.devices for delta in (-90, 90))}
    )
    result = kdb.Region()
    for low, high in itertools.pairwise(ys):
        result += region & box(-half, low, half, high)
    return result


def fracture_carrier(study: Study) -> kdb.Region:
    """Open polygon holes through pad centers on straight mask edges.

    Returns:
        Exact mask pieces with no diagonal GDS hole bridges.
    """
    half = study.parameters.carrier_die / 2
    pieces = kdb.Region()
    for net in study.nets:
        if net.physical_layer != "base_metal":
            continue
        gap = net.envelope - net.core
        if net.ports:
            x = net.ports[0][0]
            pieces += gap & box(-half, -half, x, half)
            pieces += gap & box(x, -half, half, half)
        else:
            # This cut crosses the straight vertical inlet after the first bend.
            y = net.points[0][1] + 80
            pieces += gap & box(-half, -half, half, y)
            pieces += gap & box(-half, y, half, half)
    return pieces


def read_layer(path: Path, layer: tuple[int, int], *, mirror: bool = False) -> kdb.Region:
    """Read and optionally unmirror a physical GDS layer.

    Returns:
        Merged geometry in assembly coordinates.
    """
    layout = kdb.Layout()
    layout.read(str(path))
    region = kdb.Region(layout.top_cell().begin_shapes_rec(layout.layer(*layer))).merged()
    if mirror:
        region.transform(kdb.ICplxTrans(kdb.ICplxTrans.M90))
    return region


def write_table(path: Path, records: list[dict]) -> None:
    """Write a UTF-8 table with a stable header."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def export(study: Study, output: Path) -> None:
    """Write masks and records, mirroring the carrier exactly once."""
    output.mkdir(parents=True, exist_ok=True)
    p = study.parameters
    qlayout, clayout = kdb.Layout(), kdb.Layout()
    qlayout.dbu = clayout.dbu = DBU
    qt = qlayout.create_cell("QF36_TQTC_QUANTUM")
    ct = clayout.create_cell("QF36_TQTC_CARRIER")
    qt.shapes(qlayout.layer(1, 0)).insert(fracture_mask(study.qubit_gap, study))
    ct.shapes(clayout.layer(1, 0)).insert(fracture_carrier(study))
    qt.shapes(qlayout.layer(100, 0)).insert(floor(p.qubit_die))
    ct.shapes(clayout.layer(100, 0)).insert(floor(p.carrier_die))
    bridge_layer = clayout.layer(22, 2)
    bridge_opening_layer = clayout.layer(22, 3)
    for net in study.nets:
        if net.physical_layer == "bridge":
            ct.shapes(bridge_layer).insert(net.core)
            ct.shapes(bridge_opening_layer).insert(net.envelope - net.core)
    for device in study.devices:
        cell = qlayout.create_cell(device.name + "_SQUID")
        for junction in device.junctions:
            cell.shapes(qlayout.layer(2, 0)).insert(junction.metal)
            cell.shapes(qlayout.layer(4, 0)).insert(junction.patch)
        qt.insert(kdb.CellInstArray(cell.cell_index(), kdb.Trans()))
        qt.shapes(qlayout.layer(68, 2)).insert(
            kdb.DText(device.name, kdb.DTrans(device.x, device.y))
        )
        qt.shapes(qlayout.layer(100, 6)).insert(
            box(device.x - 100, device.y - 80, device.x + 100, device.y + 80)
        )
    # Bond layers are registration proposals; their process mapping is unqualified.
    for x, y in study.bumps:
        qt.shapes(qlayout.layer(148, 1)).insert(disk(x, y, p.ubm_diameter))
        qt.shapes(qlayout.layer(149, 1)).insert(disk(x, y, p.bump_diameter))
        ct.shapes(clayout.layer(20, 2)).insert(disk(x, y, p.ubm_diameter))
        ct.shapes(clayout.layer(21, 2)).insert(disk(x, y, p.bump_diameter))
    ct.transform(kdb.ICplxTrans(kdb.ICplxTrans.M90))
    for name, layout in (("qubit", qlayout), ("carrier", clayout)):
        for extension in ("gds", "oas"):
            layout.write(str(output / f"qf36_tqtc_{name}.{extension}"))
    devices = [
        {
            "id": item.name,
            "role": item.role,
            "x_um": item.x,
            "y_um": item.y,
            "neighbors": list(item.neighbors),
            "orientation": item.orientation,
            "island_nodes": [item.name + ".A", item.name + ".B"],
            "junctions": [
                {
                    "id": item.name + f".J{i}",
                    "nodes": [item.name + ".A", item.name + ".B"],
                    "overlap_um2": junction.overlap.area() * DBU**2,
                }
                for i, junction in enumerate(item.junctions)
            ],
        }
        for item in study.devices
    ]
    capacitors = []
    for item in study.couplers:
        first, second = item.neighbors
        nodes = [(item.name + ".A", first + ".A"), (item.name + ".B", second + ".B")]
        if item.orientation == "vertical":
            nodes = [(item.name + ".B", first + ".A"), (item.name + ".A", second + ".B")]
        capacitors.extend(
            {"nodes": pair, "gap_um": p.coupling_gap, "capacitance_fF": None} for pair in nodes
        )
    ports = [
        {
            "id": net.name + f"_P{i}",
            "net": net.name,
            "role": net.role,
            "assembly_x_um": x,
            "assembly_y_um": y,
            "carrier_mask_x_um": -x,
            "carrier_mask_y_um": y,
            "physical_layer": "1/0 negative metal",
            "target": net.target,
        }
        for net in study.nets
        for i, (x, y) in enumerate(net.ports)
    ]
    routes = [
        {
            "id": net.name,
            "role": net.role,
            "target": net.target,
            "ports": net.ports,
            "centerline_um": net.points,
            "radius_um": net.radius,
            "length_um": net.length,
            "unloaded_target_length_um": net.target_length,
            "physical_layer": "carrier base metal",
        }
        for net in study.nets
    ]
    write_json(
        output / "netlist.json",
        {
            "devices": devices,
            "coupling_capacitors": capacitors,
            "carrier_nets": routes,
            "flux_termination": "short to common ground",
        },
    )
    write_json(output / "parameters.json", asdict(p))
    write_table(output / "ports.csv", ports)
    write_table(
        output / "devices.csv",
        [
            {
                "id": item.name,
                "role": item.role,
                "x_um": item.x,
                "y_um": item.y,
                "orientation": item.orientation,
                "neighbors": ",".join(item.neighbors),
            }
            for item in study.devices
        ],
    )
    write_table(
        output / "bumps.csv",
        [
            {
                "id": f"G{i:03}",
                "assembly_x_um": x,
                "assembly_y_um": y,
                "carrier_mask_x_um": -x,
                "carrier_mask_y_um": y,
                "net": "GND",
            }
            for i, (x, y) in enumerate(study.bumps)
        ],
    )
