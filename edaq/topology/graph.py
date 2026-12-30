"""Logical topology, independent of device geometry and physical placement."""

import json
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .spec import CouplingSpec, DeviceSpec, TopologySpec


@dataclass(frozen=True)
class TopologyGraph:
    nodes: tuple[str, ...]
    edges: tuple[tuple[str, str], ...] = ()
    positions: dict[str, tuple[float, float]] = field(default_factory=dict)
    provenance: dict = field(default_factory=lambda: {"mode": "custom"})

    def __post_init__(self):
        if not self.nodes or len(set(self.nodes)) != len(self.nodes):
            raise ValueError("Topology needs unique nodes and at least one node")
        if any(not isinstance(n, str) or not n for n in self.nodes):
            raise ValueError("Topology node names must be nonempty strings")
        if self.positions and set(self.positions) != set(self.nodes):
            raise ValueError("Logical positions must specify every topology node")
        if any(
            len(p) != 2 or not all(math.isfinite(v) for v in p) for p in self.positions.values()
        ):
            raise ValueError("Logical topology positions must be finite pairs")
        if len(set(map(tuple, self.positions.values()))) != len(self.positions):
            raise ValueError("Logical topology positions must be distinct")
        seen = set()
        for a, b in self.edges:
            if a not in self.nodes or b not in self.nodes or a == b:
                raise ValueError(f"Invalid topology edge {a}/{b}")
            pair = frozenset((a, b))
            if pair in seen:
                raise ValueError(f"Duplicate undirected topology edge {a}/{b}")
            seen.add(pair)

    def add_node(self, name, position=None):
        positions = dict(self.positions)
        if positions and position is None:
            raise ValueError("New node requires a logical position")
        if position is not None:
            positions[name] = tuple(position)
        return replace(self, nodes=(*self.nodes, name), positions=positions)

    def remove_node(self, name):
        if name not in self.nodes:
            raise KeyError(name)
        return replace(
            self,
            nodes=tuple(n for n in self.nodes if n != name),
            edges=tuple(e for e in self.edges if name not in e),
            positions={n: p for n, p in self.positions.items() if n != name},
        )

    def add_edges(self, edges):
        return replace(self, edges=(*self.edges, *(tuple(e) for e in edges)))

    def remove_edge(self, left, right):
        pair = frozenset((left, right))
        remaining = tuple(e for e in self.edges if frozenset(e) != pair)
        if len(remaining) == len(self.edges):
            raise KeyError((left, right))
        return replace(self, edges=remaining)

    def add_grid_edges(self, *, rows=(), columns=()):
        """Original EDA-Q batch row/column adjacent connections on logical coordinates."""
        if not rows and not columns:
            raise ValueError("Select logical rows or columns")
        if not self.positions:
            raise ValueError("Batch edges need logical grid positions")
        if set(rows) - {p[1] for p in self.positions.values()} or set(columns) - {
            p[0] for p in self.positions.values()
        }:
            raise ValueError("Selected logical row or column is outside the topology")
        candidates = []
        existing = {frozenset(e) for e in self.edges}
        for i, a in enumerate(self.nodes):
            x, y = self.positions[a]
            for b in self.nodes[i + 1 :]:
                u, v = self.positions[b]
                if (
                    (y == v and y in rows and abs(x - u) == 1)
                    or (x == u and x in columns and abs(y - v) == 1)
                ) and frozenset((a, b)) not in existing:
                    candidates.append((a, b))
        return self.add_edges(candidates)

    def select_models(
        self, qubit="qfoundry.squid", coupler="squid_bridge", *, devices=None, couplings=None
    ):
        """Bind logical identities to device choices, preserving every edge identity."""
        devices, couplings = devices or {}, couplings or {}
        if set(devices) - set(self.nodes) or set(couplings) - set(range(len(self.edges))):
            raise ValueError("Model override refers to unknown topology node or edge index")
        selected_devices = tuple(devices.get(n, DeviceSpec(n, qubit)) for n in self.nodes)
        selected_edges = tuple(
            couplings.get(i, CouplingSpec(f"C{i:03d}", a, b, coupler))
            for i, (a, b) in enumerate(self.edges)
        )
        if any(d.name != n for d, n in zip(selected_devices, self.nodes, strict=True)):
            raise ValueError("Device override must preserve topology node identity")
        if any(
            frozenset((e.left, e.right)) != frozenset(pair)
            for e, pair in zip(selected_edges, self.edges, strict=True)
        ):
            raise ValueError("Coupler override must preserve topology edge endpoints")
        return TopologySpec(selected_devices, selected_edges, provenance=self.provenance)

    def save(self, path):
        Path(path).write_text(
            json.dumps({"schema_version": 1, **asdict(self)}, indent=2), encoding="utf-8"
        )

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.pop("schema_version", None) != 1:
            raise ValueError("Unsupported topology schema version")
        return cls(
            tuple(data["nodes"]),
            tuple(tuple(e) for e in data["edges"]),
            {n: tuple(p) for n, p in data["positions"].items()},
            data["provenance"],
        )


def custom_topology(*, nodes=None, positions=None, edges=()):
    positions = {n: tuple(p) for n, p in (positions or {}).items()}
    return TopologyGraph(
        tuple(nodes if nodes is not None else positions), tuple(tuple(e) for e in edges), positions
    )


def from_edaq_options(options):
    """Import original EDA-Q positions/edges; coordinates stay dimensionless."""
    positions = options["positions"]
    graph = custom_topology(positions=positions, edges=options.get("edges", ()))
    return replace(graph, provenance={"mode": "custom", "source": "EDA-Q.options"})
