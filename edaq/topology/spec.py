"""Geometry-independent topology intent, model registration and port allocation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DeviceSpec:
    name: str
    model: str
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class CouplingSpec:
    name: str
    left: str
    right: str
    model: str = "squid_bridge"
    left_terminal: str | None = None
    right_terminal: str | None = None
    gap: float | None = None
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class TopologySpec:
    devices: tuple[DeviceSpec, ...]
    couplings: tuple[CouplingSpec, ...]
    provenance: dict = field(default_factory=dict)

    def validate(self, placement=None):
        names = [d.name for d in self.devices]
        if not names or len(names) != len(set(names)):
            raise ValueError("Duplicate device name")
        if placement is not None and set(placement) != set(names):
            raise ValueError("Placement must specify exactly the topology device names")
        if placement is not None and any(
            len(p) != 2 or not all(math.isfinite(v) for v in p) for p in placement.values()
        ):
            raise ValueError("Placement coordinates must be finite pairs in metres")
        if placement is not None and len(set(map(tuple, placement.values()))) != len(names):
            raise ValueError("Device centers must be distinct")
        seen, edges = set(names), set()
        pairs = set()
        for edge in self.couplings:
            if edge.name in seen or edge.name in edges:
                raise ValueError(f"Duplicate topology name: {edge.name}")
            if edge.left not in seen or edge.right not in seen or edge.left == edge.right:
                raise ValueError(f"Invalid coupling endpoints: {edge.name}")
            pair = frozenset((edge.left, edge.right))
            if pair in pairs:
                raise ValueError(f"Duplicate coupling pair: {edge.name}")
            if edge.gap is not None and (not math.isfinite(edge.gap) or edge.gap <= 0):
                raise ValueError("Capacitive gap must be positive")
            pairs.add(pair)
            edges.add(edge.name)
