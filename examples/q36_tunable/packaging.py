# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Build registered bonds and individual ground straps from the serialized masks."""

import csv
import json
import math
from pathlib import Path

import klayout.db as k
from scipy.spatial import cKDTree

from edaq.packaging import disk
from edaq.pdk.qfoundry import DBU, box

from .export import read_layer, write_table
from .layout import floor


def complete(source: Path, dest: Path, parameters):
    dest.mkdir(parents=True, exist_ok=True)
    qfile, cfile = [source / f"qf36_tqtc_{part}.gds" for part in ("qubit", "carrier")]
    qmetal = (floor(20000) - read_layer(qfile, (1, 0))).merged()
    metal = (floor(24000) - read_layer(cfile, (1, 0), mirror=True)).merged()
    # Preserve the actual 26 quantum ground components identified by existing bump contacts.
    groundq = qmetal.interacting(read_layer(qfile, (148, 1))).merged()
    groundc = metal.interacting(box(-11999, -11999, -11990, -11990)).merged()
    nets = json.loads((source / "netlist.json").read_text())["carrier_nets"]
    conductors = k.Region()
    for n in nets:
        width = 8 if n["role"] in ("resonator", "feedline") else 15.5
        conductors.insert(
            k.DPath([k.DPoint(*p) for p in n["centerline_um"]], width + 14).polygon().to_itype(DBU)
        )
    potential = (groundq & (groundc - conductors)).sized(-105000)
    # A fill lattice plus the original points covers each quantum ground island.
    grid = k.Region()
    for x in range(-9750, 9751, 375):
        for y in range(-9750, 9751, 375):
            grid += box(x - 0.01, y - 0.01, x + 0.01, y + 0.01)
    points = [
        (p.bbox().center().x * DBU, p.bbox().center().y * DBU)
        for p in grid.inside(potential).each()
    ]
    tree = cKDTree(points)
    old = list(csv.DictReader((source / "bumps.csv").open()))
    for row in old:
        x, y = float(row["assembly_x_um"]), float(row["assembly_y_um"])
        if tree.query((x, y))[0] >= 250:
            points.append((x, y))
    tree = cKDTree(points)
    if not (len(points) >= 1000 and min(tree.query(points, k=2)[0][:, 1]) >= 250):
        raise ValueError("Bump density or minimum center spacing failed")
    bumps, ubm = k.Region(), k.Region()
    for x, y in points:
        bumps += disk(x, y, 30)
        ubm += disk(x, y, 50)
    if not (min((k.Region(poly) & bumps).count() for poly in groundq.each()) >= 2):
        raise ValueError("Quantum ground region lacks two bump contacts")
    # Transverse straps on straight CPW sections. Both landing windows must be over ground.
    spans, feet = k.Region(), k.Region()
    candidates = []
    for n in nets:
        for a, b in zip(n["centerline_um"], n["centerline_um"][1:], strict=False):
            length = math.dist(a, b)
            if length < 165:
                continue
            count = math.ceil(length / 400)
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length

            def rect(x, y, t0, t1, half, ux=ux, uy=uy):
                return k.Region(
                    k.DPolygon(
                        [
                            k.DPoint(x + u * ux - v * uy, y + u * uy + v * ux)
                            for u, v in [(-half, t0), (half, t0), (half, t1), (-half, t1)]
                        ]
                    ).to_itype(DBU)
                )

            for i in range(count):
                t = length * (i + 0.5) / count
                x, y = a[0] + t * ux, a[1] + t * uy
                if abs(x) > 10600 or tree.query((x, y))[0] < 90:
                    continue
                # Keep the narrow crossover and flare the ends around 10.2 um contacts.
                inner = parameters.bridge_contact_inner_edge
                half = parameters.bridge_contact_size / 2
                outer = inner + 2 * half
                foot = rect(x, y, -outer, -inner, half) + rect(x, y, inner, outer, half)
                cross = rect(x, y, -inner - half, inner + half, parameters.tunnel_bridge_width / 2)
                span = (cross + foot.sized(round(parameters.bridge_metal_enclosure / DBU))).merged()
                candidates.append((span, foot, n["id"], x, y))
                feet += foot
    bad = ((feet - groundc.sized(-2010)) + (feet & conductors.sized(2010))).merged()
    badspans = k.Region()
    for span, foot, *_ in candidates:
        if not (foot & bad).is_empty():
            badspans += span
    feet = k.Region()
    rows = []
    locations = cKDTree([(x, y) for _, _, _, x, y in candidates])
    selected = set()
    for index, (span, foot, name, x, y) in enumerate(candidates):
        if not (span & badspans).is_empty():
            continue
        nearby = selected.intersection(locations.query_ball_point((x, y), 65))
        if any(not (span.sized(2010) & candidates[i][0]).is_empty() for i in nearby):
            continue
        selected.add(index)
        spans += span
        feet += foot
        rows.append(dict(line=name, x_um=x, y_um=y))
    if {row["line"] for row in rows} != {net["id"] for net in nets}:
        raise ValueError("A carrier line has no ground bridge")
    if not (spans.merged().count() == len(rows) and feet.merged().count() == 2 * len(rows)):
        raise ValueError("Bridge or landing windows overlap")
    if not ((feet - groundc).is_empty() and (feet & conductors).is_empty()):
        raise ValueError("Bridge foot is outside ground or touches a signal")
    write_table(dest / "ground-bridges.csv", rows)
    write_table(
        dest / "bumps.csv",
        [
            dict(
                id=f"G{i:04}",
                assembly_x_um=x,
                assembly_y_um=y,
                carrier_mask_x_um=-x,
                carrier_mask_y_um=y,
                net="GND",
            )
            for i, (x, y) in enumerate(points)
        ],
    )
    bond = []
    for side in (-1, 1):
        for i in range(71):
            x, y = side * 11500, (i - 35) * 300
            if not ((box(x - 60, y - 40, x + 60, y + 40) - groundc).is_empty()):
                raise ValueError("Ground bond site lacks uninterrupted metal")
            bond.append(
                dict(
                    id=f"GND_{side:+d}_{i:02}",
                    assembly_x_um=x,
                    assembly_y_um=y,
                    width_um=120,
                    height_um=80,
                )
            )
    write_table(dest / "ground-bond-sites.csv", bond)
    for file, groups, mirror in [
        (qfile, [(148, 1, ubm), (149, 1, bumps)], False),
        (cfile, [(20, 2, ubm), (21, 2, bumps), (22, 2, spans), (22, 3, feet)], True),
    ]:
        layout = k.Layout()
        layout.read(str(file))
        for a, b, region in groups:
            layer = layout.layer(a, b)
            layout.clear_layer(layer)
            drawn = region.transformed(k.ICplxTrans(k.ICplxTrans.M90)) if mirror else region
            layout.top_cell().shapes(layer).insert(drawn)
        for ext in ("gds", "oas"):
            path = dest / file.with_suffix("." + ext).name
            layout.write(str(path))
            for a, b, region in groups:
                if not ((read_layer(path, (a, b), mirror=mirror) ^ region).is_empty()):
                    raise ValueError("Serialized package geometry differs")
            if not ((read_layer(path, (1, 0)) ^ read_layer(file, (1, 0))).is_empty()):
                raise ValueError("Packaging changed base metal")
    return dict(
        bumps=len(points),
        bridges=len(rows),
        nets_with_bridges=len(set(r["line"] for r in rows)),
        ground_bond_sites=len(bond),
    )
