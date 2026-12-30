"""OpenCASCADE solids for Palace package interconnect boundaries (millimetres)."""

import math

import numpy as np
from shapely.geometry import LineString


def _loop(occ, coords):
    points = [occ.addPoint(*xyz) for xyz in coords]
    edges = [occ.addLine(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)]
    return occ.addCurveLoop(edges)


def _airbridge(occ, pts, width, thickness):
    # Extrude the mitred side profile transversely, preserving rectangular
    # risers, horizontal landing faces, and the specified span thickness.
    delta = pts[-1, :2] - pts[0, :2]
    length = np.linalg.norm(delta)
    direction = delta / length
    transverse = np.array([-direction[1], direction[0]]) * width
    origin = pts[0, :2] - transverse / 2
    profile = LineString(zip((0, 0, length, length), pts[:, 2], strict=True))
    outline = profile.buffer(thickness / 2, cap_style="flat", join_style="mitre")
    coords = [(*tuple(origin + s * direction), z) for s, z in list(outline.exterior.coords)[:-1]]
    face = occ.addPlaneSurface([_loop(occ, coords)])
    result = occ.extrude([(2, face)], *transverse, 0)
    return next(entity for entity in result if entity[0] == 3)


def _wirebond(occ, pts, radius):
    # The cylindrical segments have spherical elbows. Trim a sloped end
    # against its horizontal landing plane to form a conformal contact face.
    solids = [(3, occ.addSphere(*p, radius)) for p in pts[1:-1]]
    last = len(pts) - 2
    for i, (a, b) in enumerate(zip(pts[:-1], pts[1:], strict=True)):
        delta = b - a
        tangent = delta / np.linalg.norm(delta)
        low_z, high_z = min(a[2], b[2]) - radius, max(a[2], b[2]) + radius
        start, end = a.copy(), b.copy()
        for landing, sign in ((i == 0, 1), (i == last, -1)):
            if not landing:
                continue
            z = a[2] if sign == 1 else b[2]
            dz = sign * tangent[2]
            if abs(dz) < 1e-12:
                # A horizontal foot rests flat on its pad. Orient the contact
                # towards the next point of the wire, or up for a flat link.
                neighbor = pts[min(2, len(pts) - 1)] if sign == 1 else pts[max(0, len(pts) - 3)]
                if neighbor[2] >= z:
                    low_z = max(low_z, z)
                else:
                    high_z = min(high_z, z)
                continue
            reach = radius * math.hypot(*tangent[:2]) / abs(dz)
            if sign == 1:
                start -= reach * tangent
            else:
                end += reach * tangent
            if dz > 0:
                low_z = max(low_z, z)
            else:
                high_z = min(high_z, z)
        cylinder = (3, occ.addCylinder(*start, *(end - start), radius))
        if (i == 0 or i == last) and abs(tangent[2]) < 1 - 1e-12:
            xy_min = np.minimum(start[:2], end[:2]) - 2 * radius
            xy_size = np.abs(end[:2] - start[:2]) + 4 * radius
            clip = (3, occ.addBox(*xy_min, low_z, *xy_size, high_z - low_z))
            clipped, _ = occ.intersect([cylinder], [clip])
            (cylinder,) = clipped
        solids.append(cylinder)
    if len(solids) == 1:
        return solids[0]
    joined, _ = occ.fuse(solids[:1], solids[1:])
    if len(joined) != 1 or joined[0][0] != 3:
        raise ValueError("Gmsh could not construct a continuous wirebond solid")
    return joined[0]


def _link_solid(occ, link):
    pts = np.array(link.points_m) * 1e3
    width = link.width_m * 1e3
    if link.kind == "airbridge":
        return _airbridge(occ, pts, width, link.thickness_m * 1e3)
    return _wirebond(occ, pts, width / 2)
