# Mask composition/fracturing policy adapted from scpd tqtc (MIT, TUM/MQSC 2026).
"""Compile current EDA-Q geometry tables into resolved physical masks.

No opposite-datatype hole rings: layer 1/0 is the actual etched opening.
Every compile reads the current geometry tables, including edits after build.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import klayout.db as kdb

from edaq.elements.couplers.qf36_coupler import QF36Coupler
from edaq.elements.qubits.qf36_qubit import QF36Qubit
from edaq.elements.transmission_lines.qf36_route import QF36Route
from edaq.pdk.qfoundry import DBU, box, to_region


def floor(size):
    return box(-size / 2, -size / 2, size / 2, size / 2)


def disk(x, y, diameter):
    return kdb.Region(
        kdb.DPolygon(
            [
                kdb.DPoint(
                    x + diameter / 2 * math.cos(i * math.tau / 64),
                    y + diameter / 2 * math.sin(i * math.tau / 64),
                )
                for i in range(64)
            ]
        ).to_itype(DBU)
    )


def component_regions(design, component):
    regions = {}
    rows = design.geometry.polygons
    for _, row in rows[
        (rows.component_name == component.name) & rows["helper"].eq(False)
    ].iterrows():
        key = row["layer"], bool(row["subtract"])
        if key not in regions:
            regions[key] = kdb.Region()
        regions[key] += to_region(row.geometry)
    return {key: region.merged() for key, region in regions.items()}


@dataclass
class Masks:
    quantum_gap: kdb.Region
    carrier_gap: kdb.Region
    quantum_ground: kdb.Region
    carrier_ground: kdb.Region
    junctions: kdb.Region
    patches: kdb.Region
    devices: list
    routes: list
    bumps: list


def compile_masks(design):
    p = SimpleNamespace(**design.metadata["qf36_parameters"])
    qenv, qmetal, cenv, cmetal, junctions, patches = (kdb.Region() for _ in range(6))
    devices, routes = [], []
    for item in design.components.values():
        regions = component_regions(design, item)
        metal = regions.get(("base_metal", False), kdb.Region())
        envelope = regions.get(("base_metal", True), kdb.Region())
        if isinstance(item, (QF36Qubit, QF36Coupler)):
            qenv += envelope
            qmetal += metal
            jj = regions.get(("junction", False), kdb.Region())
            patch = regions.get(("patch", False), kdb.Region())
            junctions += jj
            patches += patch
            devices.append(
                SimpleNamespace(
                    component=item, metal=metal, envelope=envelope, junctions=jj, patches=patch
                )
            )
        elif isinstance(item, QF36Route):
            cenv += envelope
            cmetal += metal
            routes.append(SimpleNamespace(component=item, core=metal, envelope=envelope))
    qgap, cgap = (qenv - qmetal).merged(), (cenv - cmetal).merged()
    qground, cground = (
        (floor(p.qubit_die_um) - qenv).merged(),
        (floor(p.carrier_die_um) - cenv).merged(),
    )
    allowed = (qground & cground).sized(-round((p.bump_clearance_um + p.ubm_diameter_um / 2) / DBU))
    centers: list[tuple[float, float]] = []

    def inside(x, y, region):
        return not (box(x - 0.01, y - 0.01, x + 0.01, y + 0.01) & region).is_empty()

    for polygon in qground.each():
        component = kdb.Region(polygon)
        area = (component & allowed).merged()
        bbox = area.bbox()
        for pitch in (1000, 250):
            for ix in range(
                math.ceil(bbox.left * DBU / pitch), math.floor(bbox.right * DBU / pitch) + 1
            ):
                for iy in range(
                    math.ceil(bbox.bottom * DBU / pitch), math.floor(bbox.top * DBU / pitch) + 1
                ):
                    x, y = ix * pitch, iy * pitch
                    if inside(x, y, area) and all(
                        math.dist((x, y), center) > 150 for center in centers
                    ):
                        centers.append((x, y))
                if pitch == 250 and sum(inside(*point, component) for point in centers) >= 2:
                    break
            if sum(inside(*point, component) for point in centers) >= 2:
                break
    return Masks(
        qgap, cgap, qground, cground, junctions.merged(), patches.merged(), devices, routes, centers
    )


def fracture_quantum(region, masks, half):
    ys = sorted(
        {
            -half,
            half,
            *(d.component.pos_y * 1e6 + delta for d in masks.devices for delta in (-90, 90)),
        }
    )
    result = kdb.Region()
    for low, high in zip(ys, ys[1:], strict=False):
        result += region & box(-half, low, half, high)
    return result


def fracture_carrier(masks, half):
    pieces = kdb.Region()
    for net in masks.routes:
        gap = net.envelope - net.core
        if net.component.package_ports:
            x = net.component.package_ports[0][0] * 1e6
            pieces += gap & box(-half, -half, x, half)
            pieces += gap & box(x, -half, half, half)
        else:
            y = net.component.centerline_points[0][1] * 1e6 + 80
            pieces += gap & box(-half, -half, half, y)
            pieces += gap & box(-half, y, half, half)
    return pieces


def read_layer(path, layer, mirror=False):
    layout = kdb.Layout()
    layout.read(str(path))
    if abs(layout.dbu - DBU) > 1e-12:
        raise ValueError(f"Unexpected GDS database grid: {layout.dbu}")
    result = kdb.Region(layout.top_cell().begin_shapes_rec(layout.layer(*layer))).merged()
    if mirror:
        result.transform(kdb.ICplxTrans(kdb.ICplxTrans.M90))
    return result


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def export_masks(design, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    masks = compile_masks(design)
    p = SimpleNamespace(**design.metadata["qf36_parameters"])
    qlayout, clayout = kdb.Layout(), kdb.Layout()
    qlayout.dbu = clayout.dbu = DBU
    qt, ct = qlayout.create_cell("QF36_TQTC_QUANTUM"), clayout.create_cell("QF36_TQTC_CARRIER")
    qt.shapes(qlayout.layer(1, 0)).insert(
        fracture_quantum(masks.quantum_gap, masks, p.qubit_die_um / 2)
    )
    ct.shapes(clayout.layer(1, 0)).insert(fracture_carrier(masks, p.carrier_die_um / 2))
    qt.shapes(qlayout.layer(100, 0)).insert(floor(p.qubit_die_um))
    ct.shapes(clayout.layer(100, 0)).insert(floor(p.carrier_die_um))
    for record in masks.devices:
        item = record.component
        cell = qlayout.create_cell(item.name + "_SQUID")
        cell.shapes(qlayout.layer(2, 0)).insert(record.junctions)
        cell.shapes(qlayout.layer(4, 0)).insert(record.patches)
        qt.insert(kdb.CellInstArray(cell.cell_index(), kdb.Trans()))
        x, y = item.pos_x * 1e6, item.pos_y * 1e6
        qt.shapes(qlayout.layer(68, 2)).insert(kdb.DText(item.name, kdb.DTrans(x, y)))
        qt.shapes(qlayout.layer(100, 6)).insert(box(x - 100, y - 80, x + 100, y + 80))
    for x, y in masks.bumps:
        for top, layout, ubm, bump in [
            (qt, qlayout, (148, 1), (149, 1)),
            (ct, clayout, (20, 2), (21, 2)),
        ]:
            top.shapes(layout.layer(*ubm)).insert(disk(x, y, p.ubm_diameter_um))
            top.shapes(layout.layer(*bump)).insert(disk(x, y, p.bump_diameter_um))
    ct.transform(kdb.ICplxTrans(kdb.ICplxTrans.M90))
    paths = {}
    for label, name, layout in [
        ("quantum_gds", "qubit", qlayout),
        ("carrier_gds", "carrier", clayout),
    ]:
        for extension in ("gds", "oas"):
            path = output / f"qf36_tqtc_{name}.{extension}"
            layout.write(str(path))
            paths[label if extension == "gds" else label.replace("_gds", "_oas")] = str(path)
    # Preserve the old example's filenames, replacing the obsolete masks too.
    qlayout.write(str(output / "qf36_quantum.gds"))
    clayout.write(str(output / "qf36_carrier.gds"))
    ports = []
    for record in masks.routes:
        item = record.component
        for i, (x, y) in enumerate(item.package_ports):
            ports.append(
                dict(
                    route=item.name,
                    role=item.role,
                    terminal=f"package_{i}",
                    assembly_x_um=x * 1e6,
                    assembly_y_um=y * 1e6,
                    carrier_mask_x_um=-x * 1e6,
                    carrier_mask_y_um=y * 1e6,
                )
            )
    port_file = output / "qf36_package_ports.csv"
    with port_file.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(ports[0]))
        writer.writeheader()
        writer.writerows(ports)
    paths["package_ports"] = str(port_file)

    def endpoint(ep):
        terminal = design.get_component(ep.component).get_terminal(ep.terminal)
        return dict(
            component=ep.component, terminal=ep.terminal, node=terminal.node, chip=terminal.chip
        )

    netlist = {
        "reference": design.metadata["reference"],
        "status": "engineering_review",
        "fabrication_released": False,
        "qf36_budget": design.metadata["qf36_budget"],
        "devices": [dict(name=d.component.name, **d.component.metadata) for d in masks.devices],
        "nets": [
            dict(
                name=n.name,
                role=n.role,
                endpoints=[endpoint(ep) for ep in n.endpoints],
                **n.metadata,
            )
            for n in design.connectivity.nets.values()
        ],
        "capacitive_links": [
            dict(name=c.name, left=endpoint(c.left), right=endpoint(c.right), gap_um=c.gap * 1e6)
            for c in design.connectivity.capacitive_links.values()
        ],
        "field_links": [
            dict(name=c.name, kind=c.kind, left=endpoint(c.left), right=endpoint(c.right))
            for c in design.connectivity.field_links.values()
        ],
        "ground_bump_centers_um": masks.bumps,
    }
    _json(output / "qf36_netlist.json", netlist)
    paths["netlist"] = str(output / "qf36_netlist.json")
    from edaq.qf36_validation import validate_qf36

    report = validate_qf36(design, masks=masks, output=output)
    _json(output / "verification.json", report)
    paths["verification"] = str(output / "verification.json")
    source_paths = [
        *Path(__file__).parent.glob("qf36*.py"),
        Path(__file__).parent / "pdk/qfoundry.py",
        Path(design.metadata["qfoundry_pdk"]) / "qfoundry/tech/waveguides.xml",
        *Path(design.metadata["qfoundry_pdk"]).glob(
            "qfoundry/tech/pymacros/qfoundry/junctions/*.py"
        ),
    ]
    source_paths += [
        Path(__file__).parent / file
        for file in (
            "elements/qf36_squid.py",
            "elements/qf36_geometry.py",
            "elements/qubits/qf36_qubit.py",
            "elements/couplers/qf36_coupler.py",
            "elements/transmission_lines/qf36_route.py",
        )
    ]
    _json(
        output / "provenance.json",
        {
            "parameters": design.metadata["qf36_parameters"],
            "fabrication_released": False,
            "source_sha256": {
                str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_paths
            },
            "mask_sha256": {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in output.glob("qf36_tqtc_*")
                if path.suffix in {".gds", ".oas"}
            },
        },
    )
    if not report["geometry_passed"]:
        failed = [c["name"] for c in report["checks"] if not c["passed"]]
        raise ValueError(
            f"QF36 export failed geometry review: {failed}; see {paths['verification']}"
        )
    return paths
