"""Algorithm-defined topology based on original EDA-Q topology primitives.

Grid/full/random and hex modes retain their original adjacency meaning.
External algorithms (including the original QASM optimizer) use the same registry.
"""

import math
import random
from dataclasses import replace
from pathlib import Path

from .graph import TopologyGraph, from_edaq_options


class TopologyAlgorithms:
    def __init__(self):
        self._algorithms = {}

    def register(self, name, algorithm):
        if name in self._algorithms:
            raise ValueError(f"Topology algorithm already registered: {name}")
        self._algorithms[name] = algorithm

    def generate(self, name, **options):
        if name not in self._algorithms:
            raise ValueError(f"Unknown topology algorithm {name!r}")
        graph = self._algorithms[name](**options)
        if not isinstance(graph, TopologyGraph):
            raise TypeError("Topology algorithm must return TopologyGraph")
        return replace(
            graph,
            provenance={
                **graph.provenance,
                "mode": "algorithm",
                "algorithm": name,
                "options": {k: str(v) if isinstance(v, Path) else v for k, v in options.items()},
            },
        )

    def names(self):
        return tuple(self._algorithms)


def grid_topology(
    qubits_num=None, *, rows=None, columns=None, edges="full", edge_count=None, seed=0
):
    if qubits_num is None:
        if rows is None or columns is None:
            raise ValueError("Specify qubits_num or both rows and columns")
        qubits_num = rows * columns
    for value in (qubits_num, rows, columns):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            raise ValueError("Grid dimensions must be positive integers")
    columns = columns or (
        math.ceil(qubits_num / rows) if rows else math.ceil(math.sqrt(qubits_num))
    )
    rows = rows or math.ceil(qubits_num / columns)
    if rows * columns < qubits_num:
        raise ValueError("Grid capacity is smaller than qubits_num")
    positions = {f"Q{i:02d}": (i % columns, i // columns) for i in range(qubits_num)}
    names = tuple(positions)
    candidates = tuple(
        (a, b)
        for i, a in enumerate(names)
        for b in names[i + 1 :]
        if math.dist(positions[a], positions[b]) == 1
    )
    if edges == "full":
        selected = candidates
    elif edges == "none":
        selected = ()
    elif edges in {"random", "connected"}:
        rng = random.Random(seed)
        count = edge_count if edge_count is not None else len(candidates)
        minimum = qubits_num - 1 if edges == "connected" else 0
        if not isinstance(count, int) or not minimum <= count <= len(candidates):
            raise ValueError("Requested edge count cannot fit the grid adjacency")
        shuffled = list(candidates)
        rng.shuffle(shuffled)
        random_selected: list[tuple[str, str]] = []
        if edges == "connected":
            parent = {n: n for n in names}

            def find(n):
                while n != parent[n]:
                    n = parent[n]
                return n

            for a, b in shuffled:
                if find(a) != find(b):
                    parent[find(a)] = find(b)
                    random_selected.append((a, b))
            if len(random_selected) != minimum:
                raise ValueError("Grid adjacency is disconnected")
        random_selected.extend(
            e for e in shuffled if e not in random_selected and len(random_selected) < count
        )
        selected = tuple(e for e in candidates if e in random_selected)
    else:
        raise ValueError("Grid edge mode must be full, none, random or connected")
    return TopologyGraph(names, tuple(selected), positions)


def hex_topology(cells=1):
    if not isinstance(cells, int) or not 1 <= cells <= 7:
        raise ValueError("Original EDA-Q hex mode supports 1..7 cells")
    centers = [
        (0, 0),
        *[
            (math.sqrt(3) * math.cos(i * math.pi / 3), math.sqrt(3) * math.sin(i * math.pi / 3))
            for i in range(6)
        ],
    ]
    points: list[tuple[float, float]] = []
    for cx, cy in centers[:cells]:
        for i in range(6):
            p = (
                cx + math.cos((i * 60 + 30) * math.pi / 180),
                cy + math.sin((i * 60 + 30) * math.pi / 180),
            )
            if not any(math.dist(p, old) < 1e-9 for old in points):
                points.append(p)
    positions = {f"Q{i:02d}": p for i, p in enumerate(points)}
    names = tuple(positions)
    edges = tuple(
        (a, b)
        for i, a in enumerate(names)
        for b in names[i + 1 :]
        if abs(math.dist(positions[a], positions[b]) - 1) < 1e-9
    )
    return TopologyGraph(names, edges, positions)


def original_edaq_algorithm(callback):
    """Adapt a configured original EDA-Q algorithm returning positions/edges.

    Dependencies and output directories are owned by the caller's original backend.
    No import-time Qiskit/GUI dependency is introduced into v4 topology design.
    """

    def run(**options):
        result = callback(**options)
        return from_edaq_options(result)

    return run


def default_algorithms():
    from .qasm import qasm_topology

    algorithms = TopologyAlgorithms()
    algorithms.register("grid", grid_topology)
    algorithms.register("hex", hex_topology)
    algorithms.register("qasm", qasm_topology)
    return algorithms


def generate_topology(algorithm="grid", *, algorithms=None, **options):
    return (algorithms or default_algorithms()).generate(algorithm, **options)
