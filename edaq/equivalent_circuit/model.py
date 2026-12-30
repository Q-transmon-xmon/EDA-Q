"""Physical lumped circuits. Node zero is ground, positive node IDs index node_names."""

import math
from dataclasses import dataclass

import numpy as np

from edaq.interfaces.analysis import CalculationResult, Quantity

_UNITS = {"C": "F", "L": "H", "J": "GHz"}


@dataclass(frozen=True)
class CircuitElement:
    """Oriented branch u→v. A junction value is EJ/h, flux is in flux quanta."""

    kind: str
    u: int
    v: int
    value: Quantity
    flux: float = 0.0

    def __post_init__(self):
        if self.kind not in _UNITS or self.u == self.v:
            raise ValueError("Use a C, L or J branch with distinct endpoints")
        if any(type(i) is not int or i < 0 for i in (self.u, self.v)):
            raise ValueError("Node IDs must be nonnegative integers")
        if not isinstance(self.value, Quantity):
            raise TypeError("Element values require a Quantity")
        canonical = self.value.to(_UNITS[self.kind])
        if canonical.value <= 0:
            raise ValueError("Element values must be positive")
        if not math.isfinite(self.flux) or self.kind != "J" and self.flux:
            raise ValueError("Only junctions accept a finite branch flux bias")
        object.__setattr__(self, "value", canonical)


@dataclass(frozen=True)
class CircuitModel:
    """One-based named islands and oriented branches. Offset charge is in Cooper pairs."""

    name: str
    node_names: tuple[str, ...]
    elements: tuple[CircuitElement, ...]
    offset_charge: float = 0.0
    source: str = ""

    def __post_init__(self):
        names, elements = tuple(self.node_names), tuple(self.elements)
        if not self.name or not names or not all(isinstance(n, str) and n for n in names):
            raise ValueError("Name the circuit and each island")
        if len(set(names)) != len(names) or not math.isfinite(self.offset_charge):
            raise ValueError("Circuit needs unique node names and finite offset charge")
        used = {i for el in elements for i in (el.u, el.v) if i}
        if used != set(range(1, len(names) + 1)):
            raise ValueError("Branch IDs must cover exactly the named islands")
        object.__setattr__(self, "node_names", names)
        object.__setattr__(self, "elements", elements)

    @classmethod
    def from_topology(cls, topology, *, shunts, junctions, coupling_capacitances, name="topology"):
        """Map each device to a shunted junction and each named edge to a physical capacitor."""
        topology.validate()
        names = tuple(d.name for d in topology.devices)
        indices = {n: i for i, n in enumerate(names, 1)}
        if set(shunts) != set(names) or set(junctions) != set(names):
            raise ValueError("Supply a shunt and Josephson energy for every topology device")
        if set(coupling_capacitances) != {edge.name for edge in topology.couplings}:
            raise ValueError("Supply a capacitance for every topology coupling")
        branches: list[CircuitElement] = []
        for node, i in indices.items():
            branches.extend(
                (
                    CircuitElement("C", i, 0, shunts[node]),
                    CircuitElement("J", i, 0, junctions[node]),
                )
            )
        for edge in topology.couplings:
            branches.append(
                CircuitElement(
                    "C", indices[edge.left], indices[edge.right], coupling_capacitances[edge.name]
                )
            )
        return cls(name, names, tuple(branches))

    @classmethod
    def from_capacitance_result(
        cls, result: CalculationResult, *, elements=(), name=None, rtol=1e-6
    ):
        """Convert a labelled, ground-reduced Maxwell matrix into mutual and shunt capacitors."""
        names = tuple(result.evidence.get("conductors", ()))
        if result.evidence.get("study") != "capacitance" or not names:
            raise ValueError("Expected an EM capacitance study with ordered conductor names")
        if not 0 <= rtol < 1:
            raise ValueError("Reciprocity tolerance must lie in [0, 1)")
        ids = range(1, len(names) + 1)
        keys = {f"C.{i}.{j}" for i in ids for j in ids}
        if keys != {key for key in result.outputs if key.startswith("C.")}:
            raise ValueError("Maxwell matrix must cover every conductor pair")
        cap = np.array([[result.outputs[f"C.{i}.{j}"].to("F").value for j in ids] for i in ids])
        if not np.allclose(cap, cap.T, rtol=rtol, atol=0):
            raise ValueError("Nonreciprocal Maxwell capacitance matrix")
        cap = (cap + cap.T) / 2
        if np.linalg.eigvalsh(cap)[0] <= 0:
            raise ValueError("Ground-reduced Maxwell capacitance must be positive definite")
        branches = list(elements)
        for i in ids:
            for j in range(1, i):
                mutual = -cap[i - 1, j - 1]
                if mutual < 0:
                    raise ValueError("Maxwell off-diagonal capacitances must be nonpositive")
                if mutual:
                    branches.append(CircuitElement("C", i, j, Quantity(mutual, "F")))
            shunt = cap[i - 1].sum()
            if shunt < -np.finfo(float).eps * len(names) * cap[i - 1, i - 1]:
                raise ValueError("Negative Maxwell row sum implies a negative ground shunt")
            if shunt > 0:
                branches.append(CircuitElement("C", i, 0, Quantity(shunt, "F")))
        return cls(name or result.context.subject, names, tuple(branches), source=result.request_id)
