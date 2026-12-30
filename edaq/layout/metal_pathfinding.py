"""Conservative, bounded rectilinear visibility routing in SI units.

Native Metal renders the returned CPW. This planner reserves the full CPW
envelope plus bend radius; success is subsequently checked on rendered geometry.
There is no implicit crossing, airbridge, layer change or topology rewrite.
"""

import heapq
import math
from collections.abc import Iterable

from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union
from shapely.prepared import prep


def _simplify(points: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for point in points:
        if result and math.dist(point, result[-1]) < 1e-12:
            continue
        while len(result) > 1:
            a, b = result[-2:]
            cross = (b[0] - a[0]) * (point[1] - b[1]) - (b[1] - a[1]) * (point[0] - b[0])
            if abs(cross) > 1e-18:
                break
            if sum((b[i] - a[i]) * (point[i] - b[i]) for i in (0, 1)) < 0:
                break
            result.pop()
        result.append(point)
    return result


def _visibility_path(start, end, obstacles, bounds, radius, *, max_nodes=40000):
    """Find a direction-aware path, enforcing straight length at every bend."""
    xmin, ymin, xmax, ymax = bounds
    if not box(*bounds).covers(Point(start)) or not box(*bounds).covers(Point(end)):
        raise ValueError("Endpoint access lies outside routing bounds")
    # A conservative extra radius protects the rounded corner's swept region.
    blocked = unary_union([g.buffer(radius + 2e-9, join_style=2) for g in obstacles])
    prepared = prep(blocked)
    xs: set[float] = {start[0], end[0], xmin, xmax}
    ys: set[float] = {start[1], end[1], ymin, ymax}
    for g in obstacles:
        a, b, c, d = g.bounds
        xs.update((a - radius - 4e-9, c + radius + 4e-9))
        ys.update((b - radius - 4e-9, d + radius + 4e-9))
    x_values: list[float] = sorted(x for x in xs if xmin <= x <= xmax)
    y_values: list[float] = sorted(y for y in ys if ymin <= y <= ymax)
    if len(x_values) * len(y_values) > max_nodes:
        raise ValueError(f"Routing visibility grid exceeds {max_nodes} nodes; partition the layout")
    source = (x_values.index(start[0]), y_values.index(start[1]))
    target = (x_values.index(end[0]), y_values.index(end[1]))
    # State includes the last bend: short intermediate grid edges can be straightened.
    initial = (*source, -1, *source)
    queue = [(0.0, 0.0, initial)]
    best = {initial: 0.0}
    parent: dict[tuple[int, int, int, int, int], tuple[int, int, int, int, int]] = {}
    collision: dict[tuple[tuple[int, int], tuple[int, int]], bool] = {}

    def point(node):
        return x_values[node[0]], y_values[node[1]]

    while queue:
        if len(best) > max_nodes * 8:
            raise ValueError(
                "Routing search state budget exceeded; partition the layout or change placement"
            )
        _, cost, state = heapq.heappop(queue)
        if cost != best[state]:
            continue
        i, j, direction, bi, bj = state
        if (i, j) == target:
            result = [point(state)]
            while state in parent:
                state = parent[state]
                result.append(point(state))
            return _simplify(list(reversed(result)))
        for di, dj, axis in ((1, 0, 0), (-1, 0, 0), (0, 1, 1), (0, -1, 1)):
            ni, nj = i + di, j + dj
            if not (0 <= ni < len(x_values) and 0 <= nj < len(y_values)):
                continue
            if state in parent and (ni, nj) == parent[state][:2]:
                continue
            turn = direction != -1 and axis != direction
            if turn and math.dist(point(state), point((bi, bj))) < 2 * radius - 1e-12:
                continue
            first_node, second_node = (i, j), (ni, nj)
            key = (
                (first_node, second_node)
                if first_node <= second_node
                else (second_node, first_node)
            )
            if key not in collision:
                collision[key] = prepared.intersects(LineString([point(state), point((ni, nj))]))
            if collision[key]:
                continue
            next_state = (ni, nj, axis, i if turn else bi, j if turn else bj)
            distance = math.dist(point(state), point(next_state))
            total = cost + distance + (radius if turn else 0)
            if total < best.get(next_state, math.inf):
                best[next_state], parent[next_state] = total, state
                heuristic = abs(x_values[ni] - end[0]) + abs(y_values[nj] - end[1])
                heapq.heappush(queue, (total + heuristic, total, next_state))
    raise ValueError("No planar CPW path within bounds; change placement, access or routing order")
