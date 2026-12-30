"""Exact integer-grid polygon serialization shared by native cells and layout masks."""

import klayout.db as kdb


def fracture_positive(region):
    """Resolve holes with triangles using only original integer-grid vertices."""
    from shapely import constrained_delaunay_triangles
    from shapely.geometry import Polygon

    pieces = kdb.Region()
    for polygon in region.each():
        if not polygon.holes():
            pieces.insert(polygon)
            continue
        shape = Polygon(
            [(p.x, p.y) for p in polygon.each_point_hull()],
            [[(p.x, p.y) for p in polygon.each_point_hole(i)] for i in range(polygon.holes())],
        )
        for triangle in constrained_delaunay_triangles(shape).geoms:
            pieces.insert(
                kdb.Polygon(
                    [kdb.Point(round(x), round(y)) for x, y in list(triangle.exterior.coords)[:-1]]
                )
            )
    if not (pieces.merged() ^ region).is_empty():
        raise ValueError("Positive mask triangulation differs from compiled geometry")
    return pieces


def _fracture_for_serialization(region):
    from shapely import constrained_delaunay_triangles
    from shapely.geometry import Polygon

    # GDS writer fragmentation of very large curved polygons introduces rounded
    # intersection vertices. Triangulate using only original integer vertices.
    result = kdb.Region()
    for polygon in region.each():
        if polygon.num_points() <= 4000:
            result += fracture_positive(kdb.Region(polygon))
            continue
        shape = Polygon(
            [(p.x, p.y) for p in polygon.each_point_hull()],
            [[(p.x, p.y) for p in polygon.each_point_hole(i)] for i in range(polygon.holes())],
        )
        for tri in constrained_delaunay_triangles(shape).geoms:
            result.insert(
                kdb.Polygon(
                    [kdb.Point(round(x), round(y)) for x, y in list(tri.exterior.coords)[:-1]]
                )
            )
    if not (result.merged() ^ region).is_empty():
        raise ValueError("Mask triangulation changed integer geometry")
    return result
