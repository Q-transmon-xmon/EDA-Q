"""Standalone four-wire junction and bridge/line process monitor (um)."""

import csv
from pathlib import Path

import klayout.db as db

from edaq.pdk.qfoundry import DBU, box, junction_template, move

from .export import read_layer


def create(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    layout = db.Layout()
    layout.dbu = DBU
    cell = layout.create_cell("PROCESS_MONITOR_6MM")
    die = box(-3000, -3000, 3000, 3000)
    core, gap, junctions, patches = (db.Region() for _ in range(4))
    pads = []

    def pad(x, y, name, node):
        pads.append((name, node, x, y))
        return box(x - 70, y - 70, x + 70, y + 70)

    fields = db.Region()
    for i, width in enumerate((0.265, 0.283, 0.274, 0.292, 0.300)):
        x = (i - 2) * 1060
        y = 700
        fields += box(x - 100, y - 80, x + 100, y + 80)
        jj = junction_template(width)
        # Open the moat between the two Kelvin terminals under the complete JJ.
        gap += box(x - 176, y - 36, x + 176, y + 36)
        for sign, suffix in [(1, "P"), (-1, "N")]:
            base = box(
                x - 160, y + min(20 * sign, 210 * sign), x + 160, y + max(20 * sign, 210 * sign)
            )
            node = f"J{i + 1}_{suffix}"
            for side, kind in [(-1, "I"), (1, "V")]:
                xx, yy = x + 240 * side, y + 460 * sign
                base += box(min(xx, x), y + 125 * sign - 15, max(xx, x), y + 125 * sign + 15)
                base += box(xx - 15, min(yy, y + 125 * sign), xx + 15, max(yy, y + 125 * sign))
                base += pad(xx, yy, f"{node}_{kind}", node)
            core += base - move(jj.cut, x, y)
            gap += base.sized(16000)
        junctions += move(jj.metal, x, y)
        patches += move(jj.patch.sized(2000), x, y)
    # A thru at the two main signal widths for de-embedding.
    for i, (y, width) in enumerate([(-1000, 8), (-1650, 15.5)]):
        node = f"THRU{i + 1}"
        metal = box(-2300, y - width / 2, 2300, y + width / 2)
        for side in (-1, 1):
            metal += pad(side * 2300, y, f"{node}_{side:+d}", node)
        core += metal
        gap += metal.sized(7000)
    # Isolated crossing: bridge contacts join L and R, base thru joins U and D.
    for side in (-1, 1):
        xx = side * 400
        strip = box(min(xx, side * 20), -2310, max(xx, side * 20), -2290)
        strip += pad(xx, -2300, "B_L" if side == -1 else "B_R", "BR_L" if side == -1 else "BR_R")
        core += strip
        gap += strip.sized(7000)
    crossing = box(-7.75, -2530, 7.75, -2070)
    for side in (-1, 1):
        crossing += pad(0, -2300 + 230 * side, "B_D" if side == -1 else "B_U", "BR_THRU")
    core += crossing
    gap += crossing.sized(7000)
    feet = box(-34.2, -2305.1, -24, -2294.9) + box(24, -2305.1, 34.2, -2294.9)
    span = (box(-35, -2304, 35, -2296) + feet.sized(1100)).merged()
    for layer, region in [
        ((1, 0), gap - core),
        ((2, 0), junctions),
        ((4, 0), patches),
        ((22, 2), span),
        ((22, 3), feet),
        ((100, 0), die),
        ((100, 6), fields),
    ]:
        cell.shapes(layout.layer(*layer)).insert(region)
    for name, _node, x, y in pads:
        cell.shapes(layout.layer(68, 2)).insert(db.DText(name, db.DTrans(x, y + 85)))
    for ext in ("gds", "oas"):
        layout.write(str(out / f"process_monitor.{ext}"))
    with (out / "probe_pads.csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.writer(f)
        writer.writerow(["pad", "base_conductor", "x_um", "y_um"])
        writer.writerows(pads)
    file = out / "process_monitor.gds"
    metal = (die - read_layer(file, (1, 0))).merged()
    actual = {}
    for name, node, x, y in pads:
        piece = metal.interacting(box(x - 5, y - 5, x + 5, y + 5))
        if not (piece.count() == 1 and piece.bbox() != die.bbox()):
            raise ValueError(f"Probe pad {name} failed isolation")
        actual.setdefault(node, set()).add(piece.bbox().to_s())
    if not (all(len(v) == 1 for v in actual.values())):
        raise ValueError("Kelvin pads on the same node are disconnected")
    if not (len(set.union(*actual.values())) == len(actual)):
        raise ValueError("Independent monitor nodes are shorted")
    if not (read_layer(file, (2, 0)).count() == 5 and read_layer(file, (4, 0)).count() == 10):
        raise ValueError("Monitor junction or patch count differs")
    actualfeet = read_layer(file, (22, 3))
    if not (
        (actualfeet - metal).is_empty() and (actualfeet - read_layer(file, (22, 2))).is_empty()
    ):
        raise ValueError("Bridge contacts must be on base metal and beneath the bridge")
    if not (metal.interacting(actualfeet).count() == 2 and (actualfeet & crossing).is_empty()):
        raise ValueError("Monitor crossing is shorted or disconnected")
    for layer in [(1, 0), (2, 0), (4, 0), (22, 2), (22, 3), (100, 0), (100, 6)]:
        if not ((read_layer(file, layer) ^ read_layer(file.with_suffix(".oas"), layer)).is_empty()):
            raise ValueError("GDS/OASIS monitor geometry differs")
    return len(pads)
