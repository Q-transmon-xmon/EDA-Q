"""GeoSynth Algorithms 1–3. Supply all coordinates and distances in one unit.

The eight-neighbour grid, visibility smoothing, and first-hit bisector partition
follow Tianyan's 156-qubit on_routing_new.py. This implementation preserves the
exact endpoint stubs, checks every returned polyline and uses spatially indexed
clearance tests. A geometric proximity cost stands in for unpublished EM weights.
"""

import heapq
import math
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

from shapely.geometry import LineString, Point, box
from shapely.strtree import STRtree

from edaq.elements.qf36_geometry import rounded_path

XY = tuple[float, float]
_NORMAL = {"top": (0, -1), "bottom": (0, 1), "left": (1, 0), "right": (-1, 0)}


@dataclass(frozen=True)
class Pad:
    name: str
    edge: str
    index: int
    point: XY


@dataclass(frozen=True)
class Target:
    name: str
    point: XY
    row: int
    kind: str = "control"
    block: str = ""
    access: XY | None = None
    reference: bool = False


@dataclass(frozen=True)
class Route:
    pad: str
    target: str
    points: tuple[XY, ...]
    method: str
    block: str
    reference: str


class RoutingFailure(ValueError):  # noqa: N818
    def __init__(self, pad: str, target: str, reason: str):
        self.pad, self.target, self.reason = pad, target, reason
        super().__init__(f"{pad} -> {target}: {reason}")


def _validate_bounds(bounds):
    if len(bounds) != 4 or not all(math.isfinite(x) for x in bounds):
        raise ValueError("Bounds require four finite coordinates")
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        raise ValueError("Bounds require positive width and height")


def allocate_pads(count, bounds, *, min_spacing, corner_clearance):
    """ALA. Place balanced quotas on a uniformly discretized rectangular perimeter."""
    _validate_bounds(bounds)
    if type(count) is not int or count < 0:
        raise ValueError("Pad demand must be a nonnegative integer")
    if not math.isfinite(min_spacing) or min_spacing <= 0:
        raise ValueError("Minimum spacing must be positive")
    if not math.isfinite(corner_clearance) or corner_clearance < 0:
        raise ValueError("Corner clearance must be nonnegative")
    base, remainder = divmod(count, 4)
    for extras in combinations(_NORMAL, remainder):
        result = []
        for edge in _NORMAL:
            size = base + int(edge in extras)
            if not size:
                continue
            axis = int(edge in ("left", "right"))
            lo, hi = bounds[axis], bounds[axis + 2]
            # Adjacent populated edges require an additional corner separation.
            neighbours = ("top", "bottom") if axis else ("left", "right")
            margin = corner_clearance
            if base or any(n in extras for n in neighbours):
                margin = max(margin, min_spacing / math.sqrt(2))
            span = hi - lo - 2 * margin
            if span + min_spacing * 1e-12 < (size - 1) * min_spacing:
                break
            for j in range(size):
                position = (lo + hi) / 2 if size == 1 else lo + margin + span * j / (size - 1)
                fixed = bounds[{"left": 0, "bottom": 1, "right": 2, "top": 3}[edge]]
                point = (fixed, position) if axis else (position, fixed)
                result.append(Pad(f"{edge}_{j}", edge, j, point))
        else:
            # When the die is narrower than one pitch also check the opposite edge.
            if min(bounds[2] - bounds[0], bounds[3] - bounds[1]) < min_spacing and any(
                math.dist(a.point, b.point) < min_spacing * (1 - 1e-12)
                for a, b in combinations(result, 2)
            ):
                continue
            return tuple(result)
    raise ValueError("Perimeter has insufficient capacity for a balanced pad distribution")


def _check_names(pads, targets):
    if len(pads) != len(targets):
        raise ValueError("Every pad requires exactly one target")
    for group in (pads, targets):
        if len({item.name for item in group}) != len(group):
            raise ValueError("Pad and target names must be unique within their group")
        if any(len(item.point) != 2 or not all(map(math.isfinite, item.point)) for item in group):
            raise ValueError("Pad and target coordinates must be finite pairs")
    if any(p.edge not in _NORMAL for p in pads):
        raise ValueError("Unknown pad edge")


def _split_vertical_rows(rows, order, count):
    """Use centre elements of a partially covered row; its flanks serve side pads."""
    booked = []
    for key in order:
        if not count:
            break
        row = rows[key]
        size = min(count, len(row))
        if size:
            start = (len(row) - size) // 2
            booked.append(row[start : start + size])
            del row[start : start + size]
            count -= size
    return reversed(booked)


def _outer_transmission(targets):
    """Reserve each row's two extremes for its differential readout terminals."""
    readouts = [t for t in targets if t.kind in {"transmission", "readout"}]
    controls = [t for t in targets if t.kind not in {"transmission", "readout"}]
    split = (len(readouts) + 1) // 2
    return readouts[:split] + controls + readouts[split:]


def assign_components(pads, targets):
    """SCC. Assign outer rows farthest-first, then split central rows symmetrically."""
    pads, targets = tuple(pads), tuple(targets)
    _check_names(pads, targets)
    rows = defaultdict(list)
    for target in targets:
        rows[target.row].append(target)
    for row in rows.values():
        row.sort(key=lambda t: (t.point[0], t.name))
    order = sorted(rows, key=lambda k: (-sum(t.point[1] for t in rows[k]) / len(rows[k]), k))
    edges = {
        e: deque(
            sorted(
                (p for p in pads if p.edge == e), key=lambda p: p.point[int(e in ("left", "right"))]
            )
        )
        for e in _NORMAL
    }
    mapping = {}
    for edge, keys in (("top", order), ("bottom", reversed(order))):
        slots = edges[edge]
        for row in _split_vertical_rows(rows, keys, len(slots)):
            targets_in_row = deque(_outer_transmission(row))
            while targets_in_row:
                mapping[slots.popleft().name] = targets_in_row.popleft()
                if targets_in_row:
                    mapping[slots.pop().name] = targets_in_row.pop()

    left_count, right_count = len(edges["left"]), len(edges["right"])
    if abs(left_count - right_count) > 1:
        raise ValueError("Central row symmetry requires balanced left/right pad counts")
    extra_left = left_count >= right_count
    for key in order:
        row = _outer_transmission(rows[key])
        split = len(row) // 2
        if len(row) % 2:
            split += extra_left
            extra_left = not extra_left
        for side, subset in (("left", row[:split]), ("right", list(reversed(row[split:])))):
            # Top row first. The outermost element enters the row first on each side.
            for target in subset:
                mapping[edges[side].pop().name] = target
    return mapping


class _Space:
    def __init__(self, bounds, objects, clearance):
        self.bounds = bounds
        self.objects = objects
        self.tree = STRtree(objects)
        self.clearance = clearance
        rounding = max(clearance * 1e-12, 8 * math.ulp(max(abs(v) for v in bounds)))
        self.collision_distance = clearance - min(clearance * 1e-8, rounding)

    def free(self, points):
        if not all(
            self.bounds[0] <= x <= self.bounds[2] and self.bounds[1] <= y <= self.bounds[3]
            for x, y in points
        ):
            return False
        geometry = Point(points[0]) if len(points) == 1 else LineString(points)
        return (
            geometry.is_simple
            and not self.tree.query(
                geometry, predicate="dwithin", distance=self.collision_distance
            ).size
        )

    def distance(self, geometry):
        index = self.tree.nearest(geometry)
        return math.inf if index is None else geometry.distance(self.objects[index])


def _dedup(points):
    result: list[XY] = []
    for xy in points:
        point = tuple(xy)
        if not result or point != result[-1]:
            result.append(point)
    return result


def _astar(start, stop, space, step, max_nodes):
    """Eight-neighbour A* with Euclidean lower bound and geometric proximity cost."""
    if not space.free([start]) or not space.free([stop]):
        raise ValueError("Endpoint access is obstructed or outside the die")
    if start == stop:
        return [start]
    # A clear straight segment outside the soft penalty zone attains the lower bound.
    direct = LineString([start, stop])
    if space.distance(direct) > 2 * space.clearance:
        return [start, stop]
    xmin, ymin, xmax, ymax = space.bounds
    nx, ny = math.ceil((xmax - xmin) / step), math.ceil((ymax - ymin) / step)
    sx, sy = (xmax - xmin) / nx, (ymax - ymin) / ny

    def xy(node):
        return (min(xmax, xmin + node[0] * sx), min(ymax, ymin + node[1] * sy))

    def adjacent(point):
        u, v = (point[0] - xmin) / sx, (point[1] - ymin) / sy
        return {
            (i, j)
            for i in (math.floor(u), math.ceil(u))
            for j in (math.floor(v), math.ceil(v))
            if 0 <= i <= nx and 0 <= j <= ny
        }

    @lru_cache(maxsize=max_nodes * 4)
    def cost(a, b):
        if a == b:
            return 0.0
        distance = space.distance(LineString([a, b]))
        if distance <= space.collision_distance:
            return math.inf
        # Unitless weight; zero outside two clearances. All penalties are nonnegative.
        penalty = max(0.0, 2 - distance / space.clearance)
        return math.dist(a, b) * (1 + penalty)

    goals = adjacent(stop)
    best, previous = {}, {}
    queue: list[tuple[float, float, tuple[int, int]]] = []
    for node in sorted(adjacent(start)):
        value = cost(start, xy(node))
        if math.isfinite(value):
            best[node] = value
            heapq.heappush(queue, (value + math.dist(xy(node), stop), value, node))
    winner, total = None, math.inf
    while queue:
        estimate, value, node = heapq.heappop(queue)
        if value != best[node]:
            continue
        if estimate >= total:
            break
        if node in goals:
            final = value + cost(xy(node), stop)
            if final < total:
                winner, total = node, final
        if len(best) > max_nodes:
            raise ValueError(f"A* exceeded {max_nodes} grid nodes")
        i, j = node
        for di, dj in ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, -1), (-1, 1), (1, -1)):
            neighbour = i + di, j + dj
            if not (0 <= neighbour[0] <= nx and 0 <= neighbour[1] <= ny):
                continue
            point = xy(neighbour)
            new = value + cost(xy(node), point)
            if new < best.get(neighbour, math.inf):
                best[neighbour], previous[neighbour] = new, node
                heapq.heappush(queue, (new + math.dist(point, stop), new, neighbour))
    if winner is None:
        raise ValueError("No obstacle-free A* path at the specified grid resolution")
    path = [xy(winner)]
    while winner in previous:
        winner = previous[winner]
        path.append(xy(winner))
    return _dedup([start, *reversed(path), stop])


def _smooth(path, space):
    # Tianyan's line-of-sight smoothing with hard clearance retained.
    visible = [path[0]]
    i = 0
    while i < len(path) - 1:
        j = i + 1
        while j + 1 < len(path) and space.free([path[i], path[j + 1]]):
            j += 1
        visible.append(path[j])
        i = j
    return visible


def _clean_turns(points):
    clean: list[XY] = []
    for c in _dedup(points):
        while len(clean) >= 2:
            a, b = clean[-2:]
            u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
            if abs(u[0] * v[1] - u[1] * v[0]) > 1e-12 * math.hypot(*u) * math.hypot(*v):
                break
            if u[0] * v[0] + u[1] * v[1] <= 0:
                break
            clean.pop()
        clean.append(c)
    return clean


def _physical_candidate(prefix, middle, suffix, space, radius):
    points = _dedup([*prefix, *middle, *suffix])
    if len(points) < 2 or not space.free(points):
        return None
    if radius == 0:
        return points, LineString(points)
    points = _clean_turns(points)
    try:
        sampled = _dedup(rounded_path(points, radius))
    except ValueError:
        return None
    if not space.free(sampled):
        return None
    for stub, segment in ((prefix, sampled[:2]), (suffix, sampled[-2:])):
        if len(stub) == 2:
            a, b = stub
            p, q = segment
            ux, uy = b[0] - a[0], b[1] - a[1]
            vx, vy = q[0] - p[0], q[1] - p[1]
            scale = math.hypot(ux, uy) * math.hypot(vx, vy)
            if ux * vx + uy * vy <= 0 or abs(ux * vy - uy * vx) > 1e-7 * scale:
                return None
    return points, LineString(sampled)


def _search_candidates(raw, space, smoothing, radius):
    if smoothing:
        yield _smooth(raw, space)
        if radius and len(raw) > 2:
            # The opposite visibility sweep can leave longer tangent sections.
            yield list(reversed(_smooth(raw[::-1], space)))
    if not smoothing or radius:
        yield _clean_turns(raw) if radius else raw


def _offset_turns(points, space, rank, count, side, pitch):
    """Partition each reverse bisector out to its first obstacle or the block width."""
    turns = []
    for prev, vertex, after in zip(points, points[1:], points[2:], strict=False):
        a, b = math.dist(prev, vertex), math.dist(after, vertex)
        incoming = ((vertex[0] - prev[0]) / a, (vertex[1] - prev[1]) / a)
        outgoing = ((after[0] - vertex[0]) / b, (after[1] - vertex[1]) / b)
        # Difference of the two tangent directions is the reverse interior bisector.
        ux, uy = incoming[0] - outgoing[0], incoming[1] - outgoing[1]
        length = math.hypot(ux, uy)
        if length < 1e-10:
            continue
        ux, uy = ux / length, uy / length
        cross = incoming[0] * uy - incoming[1] * ux
        if cross * side < 0:
            ux, uy = -ux, -uy
        # The perpendicular lane pitch projects onto the bisector by |sin(angle)|.
        width = (count + 1) * pitch / max(abs(cross), 1e-12)
        ray = LineString([vertex, (vertex[0] + width * ux, vertex[1] + width * uy)])
        origin = Point(vertex)
        for index in space.tree.query(ray, predicate="intersects"):
            width = min(width, origin.distance(space.objects[index].intersection(ray)))
        boundary_hit = box(*space.bounds).boundary.intersection(ray)
        if not boundary_hit.is_empty:
            width = min(width, origin.distance(boundary_hit))
        offset = width * rank / (count + 1)
        turns.append((vertex[0] + ux * offset, vertex[1] + uy * offset))
    return turns


def _blocks(pads, assignments):
    """A feedline endpoint delimits a run of control pads along the same edge."""
    groups = defaultdict(list)
    for edge in _NORMAL:
        boundary = 0
        for pad in sorted((p for p in pads if p.edge == edge), key=lambda p: p.index):
            target = assignments[pad.name]
            transmission = target.kind in {"transmission", "readout"}
            if transmission:
                boundary += 1
            label = target.block or (target.name if transmission else f"row_{target.row}")
            groups[f"{edge}:{boundary}:{label}"].append(pad)
    return groups


def synthesize_routes(
    pads,
    assignments,
    bounds,
    *,
    obstacles=(),
    clearance,
    grid_step,
    lane_spacing,
    smoothing=True,
    pad_stub=0.0,
    radius=0.0,
    max_nodes=40_000,
):
    """TRS. Return complete centreline paths in pad order or raise RoutingFailure.

    Obstacles are Shapely geometries on the routing layer. Clearance applies both
    to static geometry and to previous route centrelines. Expand obstacles or
    increase clearance to account for trace width and gap. Pad stubs follow the
    inward edge normal. Target.access reserves a final straight segment. All
    stubs and all endpoints are reserved before the first reference search.
    With a positive radius, feasibility and occupancy also use the sampled
    fixed-radius centreline and require the specified endpoint tangents.
    """
    _validate_bounds(bounds)
    pads = tuple(pads)
    if set(assignments) != {p.name for p in pads}:
        raise ValueError("Assignments must cover the supplied pads exactly")
    _check_names(pads, assignments.values())
    if not all(math.isfinite(x) and x > 0 for x in (clearance, grid_step, lane_spacing)):
        raise ValueError("Clearance, grid step and lane spacing must be finite and positive")
    if not math.isfinite(pad_stub) or pad_stub < 0 or type(max_nodes) is not int or max_nodes < 1:
        raise ValueError("Pad stub must be nonnegative and the node budget a positive integer")
    if not math.isfinite(radius) or radius < 0:
        raise ValueError("Bend radius must be finite and nonnegative")
    fixed = list(obstacles)
    if any(g is None or not g.is_valid or g.is_empty for g in fixed):
        raise ValueError("Obstacles must be valid nonempty geometries")
    anchors = {}
    reserved = {}
    for pad in pads:
        nx, ny = _NORMAL[pad.edge]
        target = assignments[pad.name]
        end = target.point if target.access is None else tuple(target.access)
        if len(end) != 2 or not all(map(math.isfinite, end)):
            raise ValueError(f"Invalid access point for {target.name}")
        start = (pad.point[0] + pad_stub * nx, pad.point[1] + pad_stub * ny)
        anchors[pad.name] = start, end
        stubs = [_dedup([pad.point, start]), _dedup([end, target.point])]
        reserved[pad.name] = [LineString(pts) if len(pts) > 1 else Point(pts[0]) for pts in stubs]
    routes = {}
    occupied: list[LineString] = []
    for block, members in _blocks(pads, assignments).items():
        center = (len(members) - 1) / 2
        # The median member in a spatially ordered bundle represents its central geometry.
        marked = [i for i, p in enumerate(members) if assignments[p.name].reference]
        if len(marked) > 1:
            raise ValueError(f"Block {block} has multiple reference routes")
        index = (
            marked[0]
            if marked
            else min(range(len(members)), key=lambda i: (abs(i - center), members[i].name))
        )
        reference = members[index]
        template = template_space = None
        for i in sorted(range(len(members)), key=lambda i: (abs(index - i), i)):
            pad = members[i]
            target = assignments[pad.name]
            start, end = anchors[pad.name]
            fixtures = [g for name, stubs in reserved.items() if name != pad.name for g in stubs]
            space = _Space(bounds, fixed + fixtures + occupied, clearance)
            prefix, suffix = _dedup([pad.point, start]), _dedup([end, target.point])
            if not space.free(prefix) or not space.free(suffix):
                raise RoutingFailure(pad.name, target.name, "Fixed endpoint stub is obstructed")
            candidate = None
            method = "reference_astar" if i == index else "fallback_astar"
            if template is not None:
                # Choose the bisector branch pointing towards this side of the ordered bundle.
                ref_start, ref_end = anchors[reference.name]
                dx, dy = ref_end[0] - ref_start[0], ref_end[1] - ref_start[1]
                side = math.copysign(
                    1, dx * (start[1] - ref_start[1]) - dy * (start[0] - ref_start[0])
                )
                count = index if i < index else len(members) - index - 1
                turns = _offset_turns(
                    template, template_space, abs(index - i), count, side, lane_spacing
                )
                candidate = _physical_candidate(prefix, turns, suffix, space, radius)
                if candidate is not None:
                    method = "bisector_template" if turns else "straight_template"
            if candidate is None:
                try:
                    raw = _astar(start, end, space, grid_step, max_nodes)
                except ValueError as exc:
                    raise RoutingFailure(pad.name, target.name, str(exc)) from exc
                for middle in _search_candidates(raw, space, smoothing, radius):
                    candidate = _physical_candidate(prefix, middle, suffix, space, radius)
                    if candidate is not None:
                        if i == index:
                            template, template_space = middle, space
                        break
                if candidate is None:
                    raise RoutingFailure(
                        pad.name,
                        target.name,
                        "Path violates endpoint tangent, bend radius or clearance",
                    )
            points, occupied_line = candidate
            routes[pad.name] = Route(
                pad.name, target.name, tuple(points), method, block, reference.name
            )
            occupied.append(occupied_line)
    return tuple(routes[p.name] for p in pads)
