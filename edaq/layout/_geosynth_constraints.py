"""GeoSynth Algorithm 4 on one routing plane. All dimensions are metres."""

import math
from collections import defaultdict, deque
from copy import deepcopy
from typing import Any

from shapely.affinity import translate
from shapely.geometry import LineString, box
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from edaq.elements.qf36_geometry import rounded_path


class ConstraintError(ValueError):
    """Tentative revisions failed. The report identifies the affected labels."""

    def __init__(self, report):
        self.report = report
        issue = report["violations"][0]
        super().__init__(f"GeoSynth GCP {issue['rule']} {issue['components']}: {issue['detail']}")


def _polygon(shape):
    if not isinstance(shape, BaseGeometry) or shape.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("Expected a polygonal physical footprint")
    if shape.is_empty or not shape.is_valid or not all(map(math.isfinite, shape.bounds)):
        raise ValueError("Invalid or empty physical footprint")
    return shape


def _footprint(record):
    if "geometry" in record:
        if "points_m" in record:
            raise ValueError("Ambiguous route and polygon geometry")
        return _polygon(record["geometry"])
    points = record["points_m"]
    if len(points) < 2 or any(len(p) != 2 or not all(map(math.isfinite, p)) for p in points):
        raise ValueError("Expected at least two finite planar coordinates")
    width, gap, radius = (record[k] for k in ("width", "gap", "radius"))
    if not all(math.isfinite(v) and v > 0 for v in (width, gap, radius)):
        raise ValueError("CPW width, gap and bend radius must be positive finite lengths")
    line = LineString(rounded_path(points, radius))
    if line.length == 0 or not line.is_simple or line.is_ring:
        raise ValueError("Control path must be open, simple and have positive length")
    half_width = width / 2 + gap
    footprint = line.buffer(half_width, cap_style="flat", join_style="mitre")
    # With tangent-sampled bends, a flat-ended, mitred strip has exactly
    # length * width area until the inside offset folds or two arms overlap.
    if not math.isclose(footprint.area, line.length * 2 * half_width, rel_tol=1e-9):
        raise ValueError("CPW envelope folds or overlaps itself")
    return footprint


def _origin(record):
    if "geometry" in record:
        return record["geometry"].centroid.coords[0]
    return record["points_m"][0]


def _follow(before, after, child):
    start, end = _origin(before), _origin(after)
    dx, dy = end[0] - start[0], end[1] - start[1]
    if "geometry" in child:
        return {"geometry": translate(child["geometry"], dx, dy)}
    return {"points_m": [(x + dx, y + dy) for x, y in child["points_m"]]}


def _dependency_graph(records, dependencies):
    graph: dict[str, dict[str, Any]] = {name: {} for name in records}
    for child, record in records.items():
        if "follows" in record:
            parent = record["follows"]
            if parent not in graph:
                raise ValueError(f"{child}: unknown parent {parent}")
            graph[parent][child] = _follow
    for parent, links in dependencies.items():
        if parent not in graph:
            raise ValueError(f"Unknown dependency parent {parent}")
        for child, adjust in links.items():
            if child not in records or not callable(adjust):
                raise ValueError(f"Invalid dependency {parent} -> {child}")
            graph[parent][child] = adjust
    return graph


def _significant(field, previous, value, epsilon):
    if field == "geometry":
        return not previous.equals_exact(value, epsilon)
    if field == "points_m":
        return len(previous) != len(value) or any(
            len(a) != len(b) or not math.isclose(math.dist(a, b), 0.0, abs_tol=epsilon)
            for a, b in zip(previous, value, strict=False)
        )
    return not math.isclose(previous, value, abs_tol=epsilon, rel_tol=0)


def _record_delta(value):
    return value.wkt if isinstance(value, BaseGeometry) else deepcopy(value)


def _apply_queue(records, graph, revisions, reason, report, epsilon, limit):
    # Queue the applied parent deltas. A multi-parent callback always sees the
    # latest child, including edits made by an earlier incoming edge.
    queue: deque[tuple[str, dict, dict]] = deque()
    touched = set()

    def apply(name, patch, source, threshold):
        old = records[name]
        patch = deepcopy(patch or {})
        if patch.keys() - ({"width", "gap", "radius", "points_m", "geometry"} & old.keys()):
            raise ValueError(f"{name}: expected edits to existing geometric fields")
        patch = {k: v for k, v in patch.items() if _significant(k, old[k], v, threshold)}
        if not patch:
            return
        if len(report["changes"]) >= limit:
            report["violations"] = [
                {"rule": "convergence", "components": [name], "detail": "Change budget exhausted"}
            ]
            raise ConstraintError(report)
        new = {**old, **patch}
        records[name] = new
        report["changes"].append(
            {
                "component": name,
                "source": source,
                "before": {k: _record_delta(old[k]) for k in patch},
                "after": {k: _record_delta(v) for k, v in patch.items()},
            }
        )
        queue.append((name, old, new))
        touched.add(name)

    for name in sorted(revisions):
        apply(name, revisions[name], reason, 0)
    while queue:
        parent, before, after = queue.popleft()
        for child, adjust in sorted(graph[parent].items()):
            patch = adjust(deepcopy(before), deepcopy(after), deepcopy(records[child]))
            apply(child, patch, parent, epsilon)
    return touched


def _critical_samples(records, shapes):
    groups: dict[str, defaultdict[str, list[str]]] = {
        key: defaultdict(list) for key in ("symmetry", "template")
    }
    boundary = {name for name, rec in records.items() if rec.get("boundary")}
    if shapes:
        for i in range(4):
            extreme = min if i < 2 else max
            boundary.add(extreme(sorted(shapes), key=lambda name: shapes[name].bounds[i]))
    for name, record in sorted(records.items()):
        for group, members in groups.items():
            if group in record:
                members[record[group]].append(name)
    return {
        "boundary": sorted(boundary),
        "symmetry": sorted(names[0] for names in groups["symmetry"].values()),
        "template": sorted(
            {n for names in groups["template"].values() for n in (names[0], names[-1])}
        ),
    }


def _check(records, dirty, shapes, bounds, obstacles, min_space, report):
    issues = [v for v in report["violations"] if dirty.isdisjoint(v["components"])]
    for name in sorted(dirty):
        shapes.pop(name, None)
        try:
            shapes[name] = _footprint(records[name])
        except (ValueError, KeyError, TypeError) as error:
            issues.append({"rule": "geometry", "components": [name], "detail": str(error)})
    samples = _critical_samples(records, shapes)
    report["critical_samples"] = samples
    critical = set().union(*samples.values())
    order = sorted(dirty & shapes.keys(), key=lambda n: (n not in critical, n))
    names = list(shapes) + list(obstacles)
    footprints = [*shapes.values(), *obstacles.values()]
    tree = STRtree(footprints)
    seen = set()
    for name in order:
        shape = shapes[name]
        if not bounds.covers(shape):
            issues.append(
                {"rule": "die_bounds", "components": [name], "detail": "Footprint outside die"}
            )
        # dwithin is inclusive. A small floating-point allowance below only
        # resolves arithmetic at exactly the specified minimum separation.
        for index in sorted(tree.query(shape, predicate="dwithin", distance=min_space)):
            other = names[index]
            pair = tuple(sorted((name, other)))
            if name == other or pair in seen:
                continue
            seen.add(pair)
            distance = shape.distance(footprints[index])
            if distance == 0 or (
                distance < min_space and not math.isclose(distance, min_space, rel_tol=1e-12)
            ):
                issues.append(
                    {
                        "rule": "obstacle_spacing" if other in obstacles else "component_spacing",
                        "components": list(pair),
                        "detail": f"Physical envelopes separated by {distance:g} m, require {min_space:g} m",
                        "distance_m": distance,
                    }
                )
    report["checked_components"].append(sorted(dirty))
    report["violations"] = issues


def propagate_constraints(
    routes,
    *,
    bounds,
    min_space,
    obstacles=None,
    dependencies=None,
    changes=None,
    refine=None,
    epsilon=1e-12,
    max_changes=None,
):
    """Apply local geometric revisions atomically and return (records, report).

    Each label names a route (points_m, width, gap, radius) or a component
    (geometry, a polygon). An optional follows relationship translates a child
    by the motion of the parent's first route vertex or polygon centroid.
    Explicit parent -> {child: adjust(before, after, child)} rules override
    this default. Rules return partial geometric fields or None. Optional
    boundary, template and symmetry tags select representatives for Eq. 21.

    Verification covers the entire supplied plane, including static polygon
    obstacles and the complete fixed-radius CPW cross section with flat port
    planes. min_space specifies the required ground web between footprints.
    Local refinement can return replacement fields via
    refine(name, record, violations, all_records). After each revision, only
    changed footprints and their spatial neighbours require rechecking.
    Unsatisfied geometry and divergent propagation raise ConstraintError.
    """
    records = deepcopy(routes)
    obstacles = {k: _polygon(v) for k, v in (obstacles or {}).items()}
    if not records or records.keys() & obstacles.keys():
        raise ValueError("Provide nonempty labeled records and distinct obstacle labels")
    if not all(math.isfinite(v) and v >= 0 for v in (min_space, epsilon)):
        raise ValueError("Spacing and convergence tolerance must be finite and nonnegative")
    if not isinstance(bounds, BaseGeometry):
        if (
            len(bounds) != 4
            or not all(map(math.isfinite, bounds))
            or bounds[2] <= bounds[0]
            or bounds[3] <= bounds[1]
        ):
            raise ValueError("Expected ordered (xmin, ymin, xmax, ymax) bounds")
        bounds = box(*bounds)
    bounds = _polygon(bounds)
    graph = _dependency_graph(records, dependencies or {})
    revisions = changes or {}
    if revisions.keys() - records.keys():
        raise ValueError("Unknown component in initial changes")
    limit = max(32, 8 * len(records)) if max_changes is None else max_changes
    if not isinstance(limit, int) or limit <= 0:
        raise ValueError("max_changes must be a positive integer")
    report: dict[str, Any] = {
        "geometry_passed": False,
        "changes": [],
        "critical_samples": {},
        "checked_components": [],
        "violations": [],
        "dependency_edges": [[p, c] for p in sorted(graph) for c in sorted(graph[p])],
    }
    _apply_queue(records, graph, revisions, "initial", report, epsilon, limit)
    shapes: dict[str, BaseGeometry] = {}
    _check(records, set(records), shapes, bounds, obstacles, min_space, report)
    while report["violations"]:
        affected = {n for v in report["violations"] for n in v["components"] if n in records}
        for name in sorted(affected) if refine else ():
            issues = [v for v in report["violations"] if name in v["components"]]
            snapshot = deepcopy(records)
            patch = refine(name, snapshot[name], deepcopy(issues), snapshot)
            dirty = _apply_queue(
                records, graph, {name: patch}, "refinement", report, epsilon, limit
            )
            if dirty:
                _check(records, dirty, shapes, bounds, obstacles, min_space, report)
                break
        else:
            raise ConstraintError(report)
    report["geometry_passed"] = True
    return records, report
