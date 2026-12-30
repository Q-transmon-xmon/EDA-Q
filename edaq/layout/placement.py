"""Convert dimensionless topology positions to explicit physical placement in metres."""

import math
from dataclasses import replace

import networkx as nx


def _embed_component(graph, nodes, budget):
    """Fit unit cardinal edges on a compact grid, preserving node identities."""
    count = len(nodes)
    if count == 1:
        return {nodes[0]: (0, 0)}
    if max(graph.degree(n) for n in nodes) > 4 or not nx.is_bipartite(graph):
        raise ValueError(
            "Topology requires non-grid connections; supply logical positions and a suitable router"
        )
    # A path can always occupy a single row, including very long chains.
    if len(graph.edges) == count - 1 and max(dict(graph.degree()).values()) <= 2:
        start = next(n for n in nodes if graph.degree(n) == 1)
        return {
            n: (i, 0) for i, n in enumerate(nx.single_source_shortest_path_length(graph, start))
        }
    index = {node: i for i, node in enumerate(nodes)}
    order = [max(nodes, key=lambda n: graph.degree(n))]
    remaining = set(nodes) - set(order)
    while remaining:
        node = max(
            remaining,
            key=lambda n: (sum(v not in remaining for v in graph[n]), graph.degree(n), -index[n]),
        )
        order.append(node)
        remaining.remove(node)
    # Try compact bounding boxes first. The caller can always supply its own floorplan.
    boxes = dict.fromkeys(
        tuple(sorted((math.ceil(count / height), height), reverse=True))
        for height in range(math.isqrt(count - 1) + 1, 0, -1)
    )
    for width, height in boxes:
        for extra in (0, 1):
            columns, rows = width + extra, height + extra
            natural = {node: (i % columns, i // columns) for i, node in enumerate(nodes)}
            if all(math.dist(natural[a], natural[b]) == 1 for a, b in graph.edges):
                return natural
            result = _search_box(graph, order, columns, rows, budget)
            if result is not None:
                return result
    raise ValueError("No placement found in the searched grid bounds; supply logical positions")


def _search_box(graph, order, columns, rows, budget):
    neighbors = ((1, 0), (0, 1), (-1, 0), (0, -1))
    positions: dict[str, tuple[int, int]] = {}
    used: set[tuple[int, int]] = set()

    def search(i):
        if i == len(order):
            return True
        node = order[i]
        adjacent = [positions[n] for n in graph[node] if n in positions]
        if adjacent:
            x, y = adjacent[0]
            candidates = [(x + dx, y + dy) for dx, dy in neighbors]
        else:
            candidates = [(x, y) for y in range((rows + 1) // 2) for x in range((columns + 1) // 2)]
        for x, y in candidates:
            if not (0 <= x < columns and 0 <= y < rows) or (x, y) in used:
                continue
            if any(abs(x - u) + abs(y - v) != 1 for u, v in adjacent):
                continue
            budget[0] -= 1
            if budget[0] < 0:
                raise ValueError(
                    "Automatic grid placement search limit reached; supply logical positions"
                )
            positions[node] = (x, y)
            used.add((x, y))
            if search(i + 1):
                return True
            used.remove((x, y))
            del positions[node]
        return False

    return positions if search(0) else None


def infer_grid_positions(topology, *, search_limit=50000):
    """Place coordinate-free topology components on a deterministic nearest-neighbor grid."""
    if topology.positions:
        return topology
    if type(search_limit) is not int or search_limit < 1:
        raise ValueError("search_limit must be a positive integer")
    graph = nx.Graph()
    graph.add_nodes_from(topology.nodes)
    graph.add_edges_from(topology.edges)
    positions = {}
    offset = 0
    budget = [search_limit]
    for component in nx.connected_components(graph):
        nodes = [n for n in topology.nodes if n in component]
        placed = _embed_component(graph.subgraph(nodes), nodes, budget)
        positions.update({n: (x + offset, y) for n, (x, y) in placed.items()})
        offset += max(x for x, y in placed.values()) + 2
    return replace(topology, positions=positions)


def place_topology(topology, *, pitch=3e-3, center=True, origin=(0.0, 0.0)):
    if not math.isfinite(pitch) or pitch <= 0:
        raise ValueError("Physical pitch must be finite and positive")
    if len(origin) != 2 or not all(math.isfinite(v) for v in origin):
        raise ValueError("Placement origin must be a finite pair in metres")
    if not topology.positions:
        topology = infer_grid_positions(topology)
    xs, ys = zip(*topology.positions.values(), strict=True)
    cx, cy = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2) if center else (0, 0)
    return {
        n: ((x - cx) * pitch + origin[0], (y - cy) * pitch + origin[1])
        for n, (x, y) in topology.positions.items()
    }
