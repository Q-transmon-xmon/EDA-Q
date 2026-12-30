"""Physical design connectivity for component-to-component connectivity."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from edaq.utils.exceptions import ComponentNotFoundError

if TYPE_CHECKING:
    from .design import Design


@dataclass(frozen=True)
class Endpoint:
    component: str
    terminal: str


@dataclass(frozen=True)
class Net:
    """A routed or package-level signal with explicit terminal endpoints."""

    name: str
    role: str
    endpoints: tuple[Endpoint, ...]
    chip: str
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class CapacitiveLink:
    """A non-galvanic capacitive link between two named circuit nodes."""

    name: str
    left: Endpoint
    right: Endpoint
    gap: float
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class FieldLink:
    """A field coupling: projected across dies or planar beside a feedline."""

    name: str
    left: Endpoint
    right: Endpoint
    kind: str
    metadata: dict = field(default_factory=dict)


class Connectivity:
    """Owns nets and capacitive links; components only own geometry."""

    def __init__(self, design: Design) -> None:
        self.design = design
        self.nets: dict[str, Net] = {}
        self.capacitive_links: dict[str, CapacitiveLink] = {}
        self.field_links: dict[str, FieldLink] = {}

    def add_field_link(self, name, left, right, *, kind, metadata=None):
        if name in self.field_links:
            raise ValueError(f"Field link '{name}' already exists")
        if kind not in {
            "capacitive_projection",
            "inductive_projection",
            "planar_capacitive",
            "planar_inductive",
        }:
            raise ValueError(f"Unknown field interface: {kind}")
        a, b = Endpoint(*left), Endpoint(*right)
        self._check_endpoint(a)
        self._check_endpoint(b)
        link = FieldLink(name, a, b, kind, metadata or {})
        self.field_links[name] = link
        return link

    def _check_endpoint(self, endpoint: Endpoint) -> None:
        component = self.design.get_component(endpoint.component)
        if endpoint.terminal not in component.terminals:
            raise KeyError(
                f"Component '{endpoint.component}' has no terminal '{endpoint.terminal}'"
            )

    def add_net(
        self,
        name: str,
        role: str,
        endpoints: Iterable[tuple[str, str] | Endpoint],
        *,
        chip: str = "carrier",
        metadata: dict | None = None,
    ) -> Net:
        if name in self.nets:
            raise ValueError(f"Net '{name}' already exists")
        resolved = tuple(
            item if isinstance(item, Endpoint) else Endpoint(*item) for item in endpoints
        )
        if len(resolved) < 1:
            raise ValueError("A net requires at least one endpoint")
        for endpoint in resolved:
            self._check_endpoint(endpoint)
        net = Net(name, role, resolved, chip, metadata or {})
        self.nets[name] = net
        return net

    def add_capacitive_link(
        self,
        name: str,
        left: tuple[str, str] | Endpoint,
        right: tuple[str, str] | Endpoint,
        *,
        gap: float = 12e-6,
        metadata: dict | None = None,
    ) -> CapacitiveLink:
        if name in self.capacitive_links:
            raise ValueError(f"Capacitive link '{name}' already exists")
        left_ep = left if isinstance(left, Endpoint) else Endpoint(*left)
        right_ep = right if isinstance(right, Endpoint) else Endpoint(*right)
        self._check_endpoint(left_ep)
        self._check_endpoint(right_ep)
        link = CapacitiveLink(name, left_ep, right_ep, gap, metadata or {})
        self.capacitive_links[name] = link
        return link

    def validate(self) -> list[str]:
        """Return topology errors without mutating the design."""
        errors: list[str] = []
        for net in self.nets.values():
            for endpoint in net.endpoints:
                try:
                    self._check_endpoint(endpoint)
                except (KeyError, ValueError, ComponentNotFoundError) as exc:
                    errors.append(str(exc))
                    continue
                terminal = self.design.get_component(endpoint.component).get_terminal(
                    endpoint.terminal
                )
                if terminal.chip != net.chip:
                    errors.append(f"{net.name}: galvanic net crosses dies at {endpoint}")
        import math

        links: list[CapacitiveLink | FieldLink] = [
            *self.capacitive_links.values(),
            *self.field_links.values(),
        ]
        for link in links:
            try:
                self._check_endpoint(link.left)
                self._check_endpoint(link.right)
                a = self.design.get_component(link.left.component).get_terminal(link.left.terminal)
                b = self.design.get_component(link.right.component).get_terminal(
                    link.right.terminal
                )
                if isinstance(link, CapacitiveLink):
                    if a.interface != "capacitive" or b.interface != "capacitive":
                        errors.append(
                            f"{link.name}: terminals do not implement capacitive coupling"
                        )
                    if a.chip != b.chip or abs(math.dist(a.position, b.position) - link.gap) > 5e-9:
                        errors.append(f"{link.name}: capacitive gap or chip mismatch")
                    if abs((a.direction - b.direction) % 360 - 180) > 1e-6:
                        errors.append(f"{link.name}: capacitor terminals do not face each other")
                elif link.kind.endswith("_projection"):
                    if a.chip == b.chip or math.dist(a.position, b.position) > 1e-9:
                        errors.append(f"{link.name}: invalid cross-die projection")
                    if not any(t.interface == link.kind for t in (a, b)):
                        errors.append(f"{link.name}: incompatible field coupling interface")
                elif link.kind in {"planar_capacitive", "planar_inductive"} and a.chip != b.chip:
                    errors.append(f"{link.name}: planar coupling crosses dies")
            except (KeyError, ValueError, ComponentNotFoundError) as exc:
                errors.append(str(exc))
        return errors
