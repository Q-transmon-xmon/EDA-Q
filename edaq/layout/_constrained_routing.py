"""Constraint geometry shared by the native routing adapters."""

import math

from shapely.geometry import LineString

from edaq.elements.qf36_geometry import rounded_path_length
from edaq.layout.metal_pathfinding import _simplify, _visibility_path


class _RouteError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


class _LayoutPreflightError(ValueError):
    def __init__(self, report, message):
        super().__init__(message)
        self.report = report


def _point(value):
    if len(value) != 2 or not all(math.isfinite(x) for x in value):
        raise ValueError("Routing points must be finite SI coordinate pairs")
    return tuple(value)


def _route_length(points, radius):
    turns = [0.0]
    for a, b, c in zip(points, points[1:], points[2:], strict=False):
        u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        angle = math.atan2(abs(u[0] * v[1] - u[1] * v[0]), u[0] * v[0] + u[1] * v[1])
        turns.append(radius * math.tan(angle / 2))
    turns.append(0.0)
    if not LineString(points).is_simple:
        raise _RouteError("route_self_intersection", "Access creates a self-intersecting route")
    if any(
        math.dist(a, b) < turns[i] + turns[i + 1] - 1e-12
        for i, (a, b) in enumerate(zip(points, points[1:], strict=False))
    ):
        raise _RouteError("bend_radius", "PDK bend radius does not fit endpoint access")
    return rounded_path_length(points, radius)


def _in_bounds(p, bounds):
    return bounds[0] <= p[0] <= bounds[2] and bounds[1] <= p[1] <= bounds[3]


def _obstructions(points, obstacles):
    path = LineString(points)
    return sorted(name for name, region in obstacles.items() if path.intersects(region))


def _through(start, stop, obstacles, bounds, radius, *, diagonal):
    if diagonal and start != stop and not _obstructions([start, stop], obstacles):
        return [start, stop]
    try:
        return _visibility_path(start, stop, list(obstacles.values()), bounds, radius)
    except ValueError as exc:
        raise _RouteError(
            "no_planar_path",
            str(exc),
            blocking_components=_obstructions([start, stop], obstacles),
        ) from exc


def _length_fit(points, radius, clearance, target, tolerance, bounds, obstacles):
    nominal = _route_length(points, radius)
    if abs(nominal - target) <= tolerance:
        return points
    if nominal > target + tolerance:
        raise _RouteError(
            "length_too_short",
            "Target is shorter than the feasible route",
            length_m=nominal,
            target_m=target,
            tolerance_m=tolerance,
        )
    # Four right-angle fillets replace four pairs of tangent lengths.
    height = (target - nominal + (8 - 2 * math.pi) * radius) / 2
    step = 2 * max(radius, clearance) + 2e-9
    if height >= step:
        for i, (a, b) in enumerate(zip(points[1:-2], points[2:-1], strict=True), 1):
            length = math.dist(a, b)
            if length < 3 * step:
                continue
            u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
            lo, hi = (length - step) / 2, (length + step) / 2
            p, q = [(a[0] + t * u[0], a[1] + t * u[1]) for t in (lo, hi)]
            for sign in (1, -1):

                def dogleg(h, sign=sign, p=p, q=q, u=u):
                    x, y = -u[1] * sign * h, u[0] * sign * h
                    return [p, (p[0] + x, p[1] + y), (q[0] + x, q[1] + y), q]

                detour = dogleg(height)
                try:
                    actual = _route_length([*points[: i + 1], *detour, *points[i + 1 :]], radius)
                    # The geometry kernel samples the arcs. Correct the small
                    # sampled-versus-analytic length offset with the same kernel.
                    adjusted = height + (target - actual) / 2
                    detour = dogleg(adjusted)
                    if adjusted < step or not all(_in_bounds(xy, bounds) for xy in detour):
                        continue
                    if _obstructions(detour, obstacles):
                        continue
                    candidate = [*points[: i + 1], *detour, *points[i + 1 :]]
                    if abs(_route_length(candidate, radius) - target) <= tolerance:
                        return candidate
                except _RouteError:
                    continue
    raise _RouteError(
        "length_capacity",
        "No space for a radius- and clearance-qualified length detour",
        length_m=nominal,
        target_m=target,
        tolerance_m=tolerance,
    )


def _select_points(a, b, access, radius, clearance, obstacles, bounds, constraint):
    unknown = set(constraint) - {
        "waypoints_m",
        "fixed_points_m",
        "length_m",
        "tolerance_m",
        "diagonal",
    }
    if unknown:
        raise ValueError(f"Unknown route constraints: {sorted(unknown)}")
    target = constraint.get("length_m")
    tolerance = constraint.get("tolerance_m", 2e-9)
    if (not math.isfinite(tolerance) or tolerance < 0) or (
        target is not None and (not math.isfinite(target) or target <= 0)
    ):
        raise ValueError("Target length must be positive and tolerance nonnegative")
    fixed = constraint.get("fixed_points_m")
    waypoints = tuple(map(_point, constraint.get("waypoints_m", ())))
    if fixed is not None:
        if waypoints:
            raise ValueError("Fixed points and waypoints are mutually exclusive")
        points = list(map(_point, fixed))
        from shapely.geometry import Point

        if len(points) < 2 or math.dist(points[0], a) > 2e-9 or math.dist(points[-1], b) > 2e-9:
            raise _RouteError("fixed_access", "Fixed geometry must meet both endpoints")
        if any(
            LineString(segment).distance(Point(anchor)) > 2e-9
            for segment, anchor in ((points[:2], access[0]), (points[-2:], access[1]))
        ):
            raise _RouteError(
                "fixed_access", "Fixed geometry must preserve both endpoint access stubs"
            )
        interior = _simplify([access[0], *points[1:-1], access[1]])
        blocked = _obstructions(interior, obstacles)
        if blocked or not all(_in_bounds(p, bounds) for p in interior):
            raise _RouteError(
                "fixed_obstructed",
                "Fixed geometry intersects an obstacle or die boundary",
                blocking_components=blocked,
            )
        actual = _route_length(points, radius)
        if target is not None and abs(actual - target) > tolerance:
            raise _RouteError(
                "fixed_length",
                "Fixed geometry violates the target length",
                length_m=actual,
                target_m=target,
                tolerance_m=tolerance,
            )
        return points
    if not all(_in_bounds(p, bounds) for p in waypoints):
        raise _RouteError("waypoint_out_of_bounds", "Required waypoint is outside the routing area")
    anchors = [access[0], *waypoints, access[1]]
    diagonal = constraint.get("diagonal", False)
    modes = (True, False) if diagonal else (False,)
    error = None
    for mode in modes:
        try:
            middle = [
                xy
                for start, stop in zip(anchors, anchors[1:], strict=False)
                for xy in _through(start, stop, obstacles, bounds, radius, diagonal=mode)
            ]
            points = _simplify([a, *middle, b])
            if target is not None:
                # Preserve the original access stubs when choosing a tuning segment.
                points = [a, *_simplify(middle), b]
                return _length_fit(points, radius, clearance, target, tolerance, bounds, obstacles)
            _route_length(points, radius)
            return points
        except _RouteError as exc:
            error = exc
    assert error is not None
    raise error


def _report_markers(path, issues, cell_name):
    import klayout.db as kdb
    import klayout.rdb as krdb

    database = krdb.ReportDatabase("EDA-Q routing")
    cells = {}
    categories = {}
    for issue in issues:
        cell = cell_name or issue.get("chip") or "EDAQ_ROUTING"
        if cell not in cells:
            cells[cell] = database.create_cell(cell)
        code = issue["code"]
        if code not in categories:
            categories[code] = database.create_category(code)
        item = database.create_item(cells[cell].rdb_id(), categories[code].rdb_id())
        item.add_value(krdb.RdbItemValue(f"{issue.get('route', '')}: {issue['message']}"))
        for x, y in issue.get("positions_m", ()):
            u, v = x * 1e6, y * 1e6
            item.add_value(krdb.RdbItemValue(kdb.DBox(u - 15, v - 15, u + 15, v + 15)))
        for bounds in issue.get("obstacle_bounds_m", ()):
            item.add_value(krdb.RdbItemValue(kdb.DBox(*(value * 1e6 for value in bounds))))
    database.save(str(path))
