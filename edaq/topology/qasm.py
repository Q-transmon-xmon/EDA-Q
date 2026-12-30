"""Synthesize a nearest-neighbor chip topology from OpenQASM 2 interactions."""

import hashlib
import math
import random
from collections import Counter
from itertools import pairwise
from pathlib import Path

import networkx as nx

from .graph import TopologyGraph


def qasm_topology(path, *, columns=None, population=24, generations=40, seed=0):
    """Use a seeded genetic search to place interacting OpenQASM 2 qubits on a grid."""
    try:
        from qiskit import qasm2, transpile
    except ImportError as exc:
        raise ImportError("OpenQASM topology synthesis requires pip install edaq[qasm]") from exc
    if (
        type(population) is not int
        or population < 2
        or type(generations) is not int
        or generations < 0
    ):
        raise ValueError("population must be at least two and generations nonnegative integers")
    path = Path(path)
    circuit = qasm2.load(str(path), custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS)
    flat = transpile(circuit, basis_gates=["u", "cx"], optimization_level=0, seed_transpiler=seed)
    n = flat.num_qubits
    if not n:
        raise ValueError("OpenQASM program needs at least one qubit")
    if columns is not None and (type(columns) is not int or columns < 1):
        raise ValueError("columns must be a positive integer")
    columns = columns or math.ceil(math.sqrt(n))
    weights = Counter(
        tuple(sorted(flat.find_bit(bit).index for bit in operation.qubits))
        for operation in flat.data
        if operation.operation.name == "cx"
    )
    points = [(i % columns, i // columns) for i in range(n)]
    grid = nx.Graph()
    grid.add_nodes_from(points)
    for x, y in points:
        for neighbor in ((x - 1, y), (x, y - 1)):
            if neighbor in grid:
                grid.add_edge((x, y), neighbor)

    def cost(order):
        return sum(
            weight
            * (
                abs(points[order[i]][0] - points[order[j]][0])
                + abs(points[order[i]][1] - points[order[j]][1])
                - 1
            )
            for (i, j), weight in weights.items()
        )

    rng = random.Random(seed)
    initial = tuple(range(n))
    pool = [initial] + [tuple(rng.sample(range(n), n)) for _ in range(population - 1)]
    for _ in range(generations):
        parents = sorted(pool, key=lambda p: (cost(p), p))[: max(2, population // 2)]
        if cost(parents[0]) == 0:
            break
        pool = [parents[0]]
        while len(pool) < population:
            left, right = rng.sample(parents, 2)
            cut = rng.randrange(n)
            prefix = left[:cut]
            fixed = set(prefix)
            child = list(prefix) + [i for i in right if i not in fixed]
            if n > 1:
                a, b = rng.sample(range(n), 2)
                child[a], child[b] = child[b], child[a]
            pool.append(tuple(child))
    best = min(pool, key=lambda p: (cost(p), p))
    names = tuple(f"q{i}" for i in range(n))
    positions = {name: points[best[i]] for i, name in enumerate(names)}
    owners = {pos: name for name, pos in positions.items()}
    edges: set[tuple[str, str]] = set()
    for i, j in sorted(weights):
        route = nx.shortest_path(grid, points[best[i]], points[best[j]])
        edges.update(
            (min(owners[a], owners[b]), max(owners[a], owners[b])) for a, b in pairwise(route)
        )
    return TopologyGraph(
        names,
        tuple(sorted(edges)),
        positions,
        {
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "cx_interactions": sum(weights.values()),
            "weighted_extra_hops": cost(best),
            "initial_extra_hops": cost(initial),
        },
    )
