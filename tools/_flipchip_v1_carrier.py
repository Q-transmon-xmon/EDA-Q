"""Four-sided 600 um pad bank for the 8 by 8 flip-chip assembly. Coordinates in um."""

import math
from collections import defaultdict

import klayout.db as k
import numpy as np
from scpdk.io import ROOT, load
from scpdk.layout.geometry import DBU, box, length, rounded_points
from scpdk.layout.routing import launch, strip
from shapely.geometry import LineString, Polygon
from shapely.strtree import STRtree


def _fan(start, end, normal):
    """Interpolate ordered exits on nested rounded squares and meet both leads normally."""
    a, b = np.array(start, dtype=float), np.array(end, dtype=float)
    outward = np.array([np.sign(a[0]), 0])
    normal = np.array(normal)
    a += outward * 100
    b -= normal * 480
    angle_a, angle_b = math.atan2(a[1], a[0]), math.atan2(b[1], b[0])
    delta = (angle_b - angle_a + math.pi) % math.tau - math.pi
    t = np.linspace(0, 1, 161)
    blend = t * t * (3 - 2 * t)

    # A superellipse has a smooth change of direction through each corner.
    def radius(p):
        return np.linalg.norm(p, ord=12)

    angles = angle_a + blend * delta
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    r = (1 - t) * radius(a) + t * radius(b)
    pts = directions * (r / np.linalg.norm(directions, ord=12, axis=1))[:, None]
    # Join the radial path to the normal pad stubs with 50 um tangent fillets.
    points = [start, *map(tuple, pts), tuple(b + normal * 137)]
    return rounded_points(points[:3], 50)[:-1] + points[2:-2] + rounded_points(points[-3:], 50)[1:]


def _polygon(region):
    def ring(points):
        return [(p.x * DBU, p.y * DBU) for p in points]

    (p,) = region.merged().each()
    return Polygon(
        ring(p.each_point_hull()), [ring(p.each_point_hole(i)) for i in range(p.holes())]
    )


def carrier(devices, positions):
    """Return fabrication geometry, ports and netlist in assembly coordinates."""
    banks = defaultdict(list)
    feed_rows = sorted({y for x, y in positions.values()})
    for d in devices:
        x, y = d["x_um"], d["y_um"]
        side = -1 if x < 0 or (x == 0 and feed_rows.index(y) % 2 == 0) else 1
        if d["role"] == "qubit":
            banks[side, y].append((x - 130, y - 121, d["id"] + "_XY", "drive", d["id"]))
        banks[side, y].append((x + 65, y + 5, d["id"] + "_Z", "flux", d["id"]))
    exits = {-1: [], 1: []}
    tips = {}
    for (side, y), items in banks.items():
        for i, (tx, ty, name, role, target) in enumerate(
            sorted(items, key=lambda item: -side * item[0])
        ):
            lane = y - (350 if y in feed_rows else 80) - 55 * i
            exits[side].append((lane, name, role, target))
            tips[name] = (tx, ty)
    for i, y in enumerate(feed_rows):
        for side in exits:
            exits[side].append((y + 1100, f"R{i + 1}", "feedline", f"row{i + 1}"))
    half = 23200
    escape_x = 11600
    slots = [(i - 31.5) * 600 for i in range(64)]
    paths = {}
    for side, items in exits.items():
        # Walk the lower half-edge, full side, then upper half-edge in boundary order.
        halfslots = slots[:32] if side < 0 else slots[32:][::-1]
        pads = [((x, -half), (0, -1)) for x in halfslots[::-1]]
        pads += [((side * half, y), (side, 0)) for y in slots]
        pads += [((x, half), (0, 1)) for x in halfslots]
        for (lane, name, role, target), (pad, normal) in zip(sorted(items), pads, strict=True):
            start = (side * escape_x, lane)
            paths[side, name] = (_fan(start, pad, normal), pad, normal, role, target)

    nets = []
    ports = []
    shapes = []
    cores = k.Region()
    envelopes = k.Region()
    protected = k.Region()

    def add(name, role, target, pts, width, pads, termination):
        metal = strip(pts, width)
        gap = strip(pts, width + 14, 7, 7)
        if termination == "readout":
            x, y = pts[0]
            pad = box(x - 25, y - 25, x + 25, y + 25)
            metal += pad
            gap += pad.sized(7000)
        if termination == "ground":
            x, y = pts[-1]
            metal += box(x - width / 2, y - 1, x + width / 2, y + 9)
        for i, ((x, y), (nx, ny)) in enumerate(pads):
            core, env = launch(0, 0, 1, width)
            rot = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}[nx, ny]
            tr = k.Trans(rot, False, round(x / DBU), round(y / DBU))
            metal += core.transformed(tr)
            gap += env.transformed(tr)
            label = name if len(pads) == 1 else name + ("_IN" if i == 0 else "_OUT")
            ports.append(
                dict(
                    id=label,
                    net=name,
                    role=role,
                    target=target,
                    assembly_x_um=x,
                    assembly_y_um=y,
                    carrier_mask_x_um=-x,
                    carrier_mask_y_um=y,
                    normal_x=nx,
                    normal_y=ny,
                    pad_label=label,
                    edge_line_label=label,
                )
            )
        if not LineString(pts).is_simple:
            raise ValueError(f"{name}: self-crossing trace")
        shapes.append(_polygon(gap))
        cores.insert(metal.merged())
        envelopes.insert(gap.merged())
        nets.append(
            dict(
                id=name,
                role=role,
                target=target,
                ports=[p for p, n in pads],
                centerline_um=pts,
                length_um=length(pts),
                width_um=width,
                slot_um=7,
                termination=termination,
            )
        )

    for (side, name), (fan, pad, normal, role, target) in paths.items():
        if role == "feedline":
            if side == 1:
                continue
            right, rpad, rnormal, _, _ = paths[1, name]
            pts = fan[::-1] + right
            add(name, role, target, pts, 8, [(pad, normal), (rpad, rnormal)], "through")
        else:
            tx, ty = tips[name]
            bend = rounded_points([fan[0], (tx, fan[0][1]), (tx, ty)], 50)
            add(
                name,
                role,
                target,
                fan[:0:-1] + bend,
                15.5,
                [(pad, normal)],
                "ground" if role == "flux" else "open",
            )
    templates = load(ROOT / "cells/readout.json")
    for y in feed_rows:
        for i, (x, q) in enumerate(sorted((x, q) for q, (x, yy) in positions.items() if yy == y)):
            seq = templates[min(i, 5)]
            # Extrapolate the last two span increments of the six measured centerline templates.
            if i >= 6:
                seq = [
                    (a + (i - 5) * (a - c), b + (i - 5) * (b - d))
                    for (a, b), (c, d) in zip(seq, templates[4], strict=True)
                ]
            pts = [(x + dx, y + dy) for dx, dy in seq]
            add(q + "_R", "resonator", q, pts, 8, [], "readout")
            ex, ey = pts[-1]
            protected += box(ex - 340, ey - 50, ex + 70, ey + 100)
    tree = STRtree(shapes)
    for i, shape in enumerate(shapes):
        for j in tree.query(shape, predicate="dwithin", distance=2.999):
            if j < i:
                raise ValueError(
                    f"Ground web {shape.intersection(shapes[j]).bounds} {shape.distance(shapes[j]):.3f} um between {nets[i]['id']} and {nets[j]['id']}"
                )
    return (
        nets,
        ports,
        (envelopes - cores).merged(),
        envelopes.merged(),
        protected,
        (11880, 11880, half + 450, half + 450),
    )
