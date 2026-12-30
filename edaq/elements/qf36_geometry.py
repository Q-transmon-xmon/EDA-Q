# Geometry policy adapted from scpd/designs/qf36 (MIT, TUM/MQSC 2026).
"""PDK-grid CPW geometry; public lengths use metres."""

from __future__ import annotations

import math


def rounded_path(points, radius, samples_per_quarter=30):
    """Fixed-radius tangent circular bends; impossible bends are rejected."""
    points = [tuple(map(float, point)) for point in points]
    if len(points) < 2:
        raise ValueError("A route requires at least two points")
    turns = []
    for a, b, c in zip(points, points[1:], points[2:], strict=False):
        length1, length2 = math.dist(a, b), math.dist(b, c)
        if min(length1, length2) == 0:
            raise ValueError("Duplicate route vertices")
        u = ((b[0] - a[0]) / length1, (b[1] - a[1]) / length1)
        v = ((c[0] - b[0]) / length2, (c[1] - b[1]) / length2)
        angle = math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))
        turns.append((radius * math.tan(angle / 2), u, v, angle))
    offsets = [0, *(t[0] for t in turns), 0]
    for i in range(len(points) - 1):
        if offsets[i] + offsets[i + 1] > math.dist(points[i], points[i + 1]) + 1e-12:
            raise ValueError("The specified bend radius does not fit the polyline")
    result = [points[0]]
    for b, (offset, u, v, angle) in zip(points[1:-1], turns, strict=False):
        if angle < 1e-8:
            result.append(b)
            continue
        sign = 1 if u[0] * v[1] - u[1] * v[0] > 0 else -1
        start = (b[0] - offset * u[0], b[1] - offset * u[1])
        center = (start[0] - sign * radius * u[1], start[1] + sign * radius * u[0])
        alpha = math.atan2(start[1] - center[1], start[0] - center[0])
        count = max(2, math.ceil(angle / (math.pi / (2 * samples_per_quarter))))
        result.extend(
            (
                center[0] + radius * math.cos(alpha + sign * angle * i / count),
                center[1] + radius * math.sin(alpha + sign * angle * i / count),
            )
            for i in range(count + 1)
        )
    result.append(points[-1])
    return result


def rounded_path_length(points, radius):
    sampled = rounded_path(points, radius)
    return sum(math.dist(a, b) for a, b in zip(sampled, sampled[1:], strict=False))


def cpw_regions(points, width, gap, radius, grounded_end=False):
    import klayout.db as kdb

    from edaq.pdk.qfoundry import DBU

    # Sample in um, matching the reference initialization on the PDK grid.
    sampled = rounded_path([(x * 1e6, y * 1e6) for x, y in points], radius * 1e6)
    vertices = [kdb.DPoint(*point) for point in sampled]
    width, gap = width * 1e6, gap * 1e6
    core = kdb.Region(kdb.DPath(vertices, width, 0, 0).polygon().to_itype(DBU))
    envelope = kdb.Region(
        kdb.DPath(vertices, width + 2 * gap, gap, 0 if grounded_end else gap)
        .polygon()
        .to_itype(DBU)
    )
    return core.merged(), envelope.merged(), [(x * 1e-6, y * 1e-6) for x, y in sampled]


def launcher(x, y, width=15.5, gap=7):
    """Reference pad/taper and full etch envelope, in um."""
    import klayout.db as kdb

    from edaq.pdk.qfoundry import DBU, box

    side = 1 if x > 0 else -1
    pad = box(x - 150, y - 50, x + 150, y + 50)

    def taper(half_pad, half_line):
        return kdb.Region(
            kdb.DPolygon(
                [
                    kdb.DPoint(x - side * 140, y - half_pad),
                    kdb.DPoint(x - side * 140, y + half_pad),
                    kdb.DPoint(x - side * 350, y + half_line),
                    kdb.DPoint(x - side * 350, y - half_line),
                ]
            ).to_itype(DBU)
        )

    return (pad + taper(50, width / 2)).merged(), (
        pad.sized(30000) + taper(80, width / 2 + gap)
    ).merged()
