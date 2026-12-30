"""Ordered four-edge package fanout, independent of the component source library.

Internal routers supply left/right channel exits. Their order is retained in
an exterior routing collar; top/bottom escapes use nested corner tracks.
Lengths are metres. The returned points require rendering with the given
bend radius and the final assembly must still undergo physical verification.
"""

import math
from collections import Counter

from shapely.geometry import LineString
from shapely.strtree import STRtree

from edaq.elements.qf36_geometry import rounded_path


def _clean(points):
    result: list[tuple[float, float]] = []
    for pt in points:
        pt = tuple(pt)
        if result and math.dist(result[-1], pt) < 1e-12:
            continue
        while len(result) > 1:
            a, b = result[-2:]
            u, v = (b[0] - a[0], b[1] - a[1]), (pt[0] - b[0], pt[1] - b[1])
            if (
                abs(u[0] * v[1] - u[1] * v[0]) > 1e-18
                or sum(x * y for x, y in zip(u, v, strict=False)) < 0
            ):
                break
            result.pop()
        result.append(pt)
    return result


def plan_perimeter_fanout(
    escapes, *, pad_pitch=210e-6, min_space=1e-6, clearance=500e-6, minimum_die_size=None
):
    """Assign ordered channel exits approximately equally to all four edges.

    Each escape supplies name, position, side (left/right), width, gap and
    radius in SI units. Return per-port inward direction, tie position,
    unrounded path from the escape, required die size and edge counts. Pads
    span each final die edge uniformly, excluding corner keepouts; pad_pitch
    is a minimum. minimum_die_size optionally supplies the existing carrier
    footprint. Equal edge counts differ by at most one. Insufficient exit
    capacity or spacing raises ValueError; no implicit layer changes occur.
    """
    if not escapes:
        raise ValueError("Package fanout requires at least one escape")
    if any(not math.isfinite(v) or v <= 0 for v in (pad_pitch, min_space, clearance)):
        raise ValueError("Package dimensions must be finite and positive")
    if minimum_die_size is not None and (
        len(minimum_die_size) != 2 or any(not math.isfinite(v) or v <= 0 for v in minimum_die_size)
    ):
        raise ValueError("Minimum die size must be a finite positive pair")
    if len({e["name"] for e in escapes}) != len(escapes):
        raise ValueError("Duplicate package escape names")
    for e in escapes:
        if e["side"] not in {"left", "right"}:
            raise ValueError("Package escape side must be left or right")
        if len(e["position"]) != 2 or any(not math.isfinite(v) for v in e["position"]):
            raise ValueError("Package escape positions must be finite pairs")
        if any(not math.isfinite(e[k]) or e[k] <= 0 for k in ("width", "gap", "radius")):
            raise ValueError("Package cross-section and radius must be finite and positive")
    groups = {
        side: sorted((e for e in escapes if e["side"] == side), key=lambda e: e["position"][1])
        for side in ("left", "right")
    }
    if not all(groups.values()):
        raise ValueError("Four-edge fanout needs exits on both sides; change the internal router")
    radius = max(e["radius"] for e in escapes)
    envelope = max(e["width"] + 2 * e["gap"] for e in escapes)
    # Reserve a complete rounded corner as well as its two CPW slots.
    track = max(2 * radius + envelope + 2 * min_space, 100e-6)
    if pad_pitch < envelope + min_space:
        raise ValueError("Package pad pitch is smaller than the CPW envelope")
    n = len(escapes)
    counts = dict(
        zip(
            ("left", "right", "top", "bottom"),
            (n // 4 + int(i < n % 4) for i in range(4)),
            strict=False,
        )
    )
    # If a sparse array favours one internal bank, put the remainder on that
    # bank first. All four final quotas still differ by at most one.
    if any(len(groups[s]) < counts[s] for s in groups):
        raise ValueError("Unbalanced internal exits cannot meet four-edge quotas")
    remaining = len(groups["left"]) - counts["left"]
    top_left = min(remaining, max(0, counts["top"] // 2))
    top_left = max(top_left, remaining - counts["bottom"])
    top_counts = {"left": top_left, "right": counts["top"] - top_left}
    inner_x = max(abs(e["position"][0]) for e in escapes)
    for side, group in groups.items():
        sign = -1 if side == "left" else 1
        if any(abs(e["position"][0] - sign * inner_x) > 2e-9 for e in group):
            raise ValueError("Channel exits must lie on the two sides of one rectangle")
        if any(
            b["position"][1] - a["position"][1] < envelope + min_space
            for a, b in zip(group, group[1:], strict=False)
        ):
            raise ValueError("Channel exits do not leave a full CPW ground web")
    # Spread the ordered exits before turning the corner. This decouples dense
    # internal routing pitch from the much wider package-pad pitch.
    stage_y = {}
    for group in groups.values():
        spread: list[float] = []
        for e in group:
            spread.append(max(e["position"][1], spread[-1] + pad_pitch if spread else -math.inf))
        offset = sum(y - e["position"][1] for y, e in zip(spread, group, strict=False)) / len(group)
        stage_y.update({e["name"]: y - offset for y, e in zip(spread, group, strict=False)})
    displacement = max(abs(stage_y[e["name"]] - e["position"][1]) for e in escapes)
    a = max(
        inner_x + max(2e-3, 2 * displacement, 4 * radius),
        max(counts["top"], counts["bottom"]) * pad_pitch / 2 + clearance,
    )
    b = (
        max(max(abs(e["position"][1]) for e in escapes), max(abs(y) for y in stage_y.values()))
        + clearance
    )
    corner_count = max(
        max(top_counts.values()), max(len(groups[s]) - counts[s] - top_counts[s] for s in groups)
    )
    outer_x = a + (corner_count + 1) * track + clearance
    outer_y = b + (corner_count + 1) * track + clearance
    # Use the broad inner top/bottom edges before the final perimeter spread.
    # Their outermost paths must still turn towards the inside of the collar.
    turn_length = 2 * radius + 2e-9
    top_span = max(0, a + corner_count * track - turn_length)
    # Asymmetric banks can have fewer corner tracks on one side. Limit the
    # common span so every top/bottom horizontal segment stays inward-facing.
    for edge in ("top", "bottom"):
        for side, sign in (("left", -1), ("right", 1)):
            size = (
                top_counts[side]
                if edge == "top"
                else len(groups[side]) - counts[side] - top_counts[side]
            )
            for index in range(size):
                slot = index if sign < 0 else counts[edge] - 1 - index
                coefficient = sign * (2 * slot / (counts[edge] - 1) - 1) if counts[edge] > 1 else 0
                if coefficient > 0:
                    top_span = min(
                        top_span,
                        (a + (size - index) * track - turn_length) / coefficient,
                    )
    pads = {
        edge: [
            (2 * i / (counts[edge] - 1) - 1) * top_span if counts[edge] > 1 else 0
            for i in range(counts[edge])
        ]
        for edge in ("top", "bottom")
    }
    records = {}
    for side, group in groups.items():
        sign = -1 if side == "left" else 1
        ntop = top_counts[side]
        nbottom = len(group) - counts[side] - ntop
        selections = {
            "bottom": group[:nbottom],
            side: group[nbottom : len(group) - ntop if ntop else len(group)],
            "top": group[len(group) - ntop :] if ntop else [],
        }
        for edge, selected in selections.items():
            if edge == "bottom":
                selected = list(reversed(selected))
            for index, e in enumerate(selected):
                sx, sy = e["position"]
                dy = stage_y[e["name"]]
                points = [
                    (sx, sy),
                    (sx + sign * 2 * radius, sy),
                    (sign * (a - 2 * radius), dy),
                    (sign * a, dy),
                ]
                if edge == side:
                    end = (sign * outer_x, dy)
                    direction = 0 if sign < 0 else 180
                    points.append(end)
                else:
                    vertical = 1 if edge == "top" else -1
                    # Each bank consumes its contiguous part of the ordered
                    # top/bottom pad sequence, outside-in around the corner.
                    xs = pads[edge] if sign < 0 else list(reversed(pads[edge]))
                    px = xs[index]
                    lane = (len(selected) - index) * track
                    end = (px, vertical * outer_y)
                    points.extend(
                        [
                            (sign * (a + lane), dy),
                            (sign * (a + lane), vertical * (b + lane)),
                            (px, vertical * (b + lane)),
                            end,
                        ]
                    )
                    direction = 270 if vertical > 0 else 90
                records[e["name"]] = {
                    "name": e["name"],
                    "side": edge,
                    "position": end,
                    "direction": direction,
                    "points_m": _clean(points),
                    "escape_side": side,
                    "escape_position": e["position"],
                }
    # Spread ordered edge exits through four disjoint trapezoidal sectors.
    # Final pads cover the carrier edge, rather than forming a dense cluster
    # at its centre. Reserve normal stubs for the real fixed-radius bends.
    inset = max(clearance, 600e-6)
    corner = max(clearance, 2 * radius + envelope + min_space)
    edge_groups = {
        edge: sorted(
            (r for r in records.values() if r["side"] == edge),
            key=lambda r: r["position"][1 if edge in {"left", "right"} else 0],
        )
        for edge in ("left", "right", "top", "bottom")
    }
    smallest_pitch = (
        min(
            abs(q["position"][axis] - p["position"][axis])
            for edge, group in edge_groups.items()
            for axis in [1 if edge in {"left", "right"} else 0]
            for p, q in zip(group, group[1:], strict=False)
        )
        if any(len(g) > 1 for g in edge_groups.values())
        else pad_pitch
    )
    slope = min(4.0, 0.8 * math.sqrt(max(0, (smallest_pitch / (envelope + min_space)) ** 2 - 1)))
    if slope < 0.1:
        raise ValueError("Package pitch leaves insufficient clearance for perimeter spreading")
    final_x, final_y = outer_x + clearance, outer_y + clearance
    if minimum_die_size is not None:
        final_x = max(final_x, minimum_die_size[0] / 2 - inset)
        final_y = max(final_y, minimum_die_size[1] / 2 - inset)

    def edge_positions(extent, count):
        span = max(extent - corner, (count - 1) * pad_pitch / 2)
        return [(2 * i / (count - 1) - 1) * span if count > 1 else 0 for i in range(count)]

    # Width and height constrain one another through the diagonal fanout.
    # Grow both monotonically until every sector satisfies the slope budget.
    for _ in range(128):
        dx = dy = 0.0
        for edge, group in edge_groups.items():
            axis = 1 if edge in {"left", "right"} else 0
            targets = edge_positions(final_y if axis else final_x, len(group))
            displacement = max(
                (abs(t - r["position"][axis]) for t, r in zip(targets, group, strict=True)),
                default=0,
            )
            if axis:
                dx = max(dx, displacement / slope)
            else:
                dy = max(dy, displacement / slope)
        next_x = max(final_x, outer_x + 4 * radius + dx)
        next_y = max(final_y, outer_y + 4 * radius + dy)
        if max(next_x - final_x, next_y - final_y) < 1e-12:
            break
        final_x, final_y = next_x, next_y
    else:
        raise ValueError("Perimeter spread cannot fit the requested package pitch")
    edge_pitch = {}
    for edge, group in edge_groups.items():
        axis = 1 if edge in {"left", "right"} else 0
        targets = edge_positions(final_y if axis else final_x, len(group))
        edge_pitch[edge] = targets[1] - targets[0] if len(targets) > 1 else None
        for r, target in zip(group, targets, strict=True):
            sx, sy = r["position"]
            sign = -1 if edge in {"left", "bottom"} else 1
            if axis:
                end = (sign * final_x, target)
                extra = [(sx + sign * 2 * radius, sy), (end[0] - sign * 2 * radius, target)]
            else:
                end = (target, sign * final_y)
                extra = [(sx, sy + sign * 2 * radius), (target, end[1] - sign * 2 * radius)]
            r["points_m"] = _clean(r["points_m"] + extra + [end])
            r["position"] = end
    # Check actual fixed-radius paths and full CPW envelopes, independently
    # of the ordering construction. Do not return an unchecked assignment.
    names, shapes = [], []
    for e in escapes:
        record = records[e["name"]]
        sampled = rounded_path(record["points_m"], e["radius"])
        line = LineString(sampled)
        if not line.is_simple:
            raise ValueError(f"{e['name']}: self-intersecting package fanout")
        names.append(e["name"])
        shapes.append(line.buffer(e["width"] / 2 + e["gap"], cap_style=2))
    tree = STRtree(shapes)
    for i, shape in enumerate(shapes):
        for j in tree.query(shape.buffer(min_space - 2e-9)):
            j = int(j)
            if j > i and shape.distance(shapes[j]) < min_space - 2e-9:
                raise ValueError(f"Package fanout CPW envelopes collide: {names[i]}/{names[j]}")
    return {
        "layout": "four_sides",
        "ports": records,
        "side_counts": dict(Counter(r["side"] for r in records.values())),
        "required_size_m": (
            2 * (final_x + inset),
            2 * (final_y + inset),
        ),
        "pad_pitch_m": pad_pitch,
        "edge_pitch_m": edge_pitch,
        "edge_corner_keepout_m": corner + inset,
        "edge_inset_m": inset,
        "track_pitch_m": track,
        "escape_frame_m": (inner_x, b),
        "geometry_passed": True,
    }
