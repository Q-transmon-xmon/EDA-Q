"""Explicit device capability and connection-plan contracts.

The topology selects logical endpoints; a profile declares what a concrete
component can expose; a plan records the physical interface selected for one
topology relation.  No class inheritance or pin name is treated as a physical
capability by itself.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from edaq.core.connectivity import Endpoint

_MECHANISMS = frozenset({"electrical", "capacitive", "inductive", "field"})


@dataclass(frozen=True)
class DeviceProfile:
    """Qualified (or explicitly unqualified) capabilities for one model."""

    model: str
    kind: str
    terminal_roles: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    internal_links: tuple[Mapping[str, object], ...] = ()
    mechanisms: frozenset[str] = frozenset()
    process_requirements: tuple[str, ...] = ()
    qualification: str = "unqualified"
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if not self.model or not self.kind:
            raise ValueError("A device profile needs a model and kind")
        if self.kind not in {"qubit", "coupler", "resonator", "route", "termination", "other"}:
            raise ValueError(f"Unknown device profile kind {self.kind!r}")
        if not set(self.mechanisms) <= _MECHANISMS:
            raise ValueError(f"Unknown device interface mechanism in {self.mechanisms}")
        if self.qualification not in {"unqualified", "geometry", "engineering_review", "qualified"}:
            raise ValueError(f"Unknown profile qualification {self.qualification!r}")
        for terminal, roles in self.terminal_roles.items():
            if not terminal or not all(isinstance(role, str) and role for role in roles):
                raise ValueError("Terminal roles must use nonempty strings")

    def terminals_for(self, role: str) -> tuple[str, ...]:
        return tuple(name for name, roles in self.terminal_roles.items() if role in roles)

    def supports(self, role: str, mechanism: str) -> bool:
        return mechanism in self.mechanisms and bool(self.terminals_for(role))


@dataclass(frozen=True)
class PortBinding:
    """A concrete terminal chosen for one side of a connection."""

    endpoint: Endpoint
    role: str
    mechanism: str
    direction_tolerance: float = 1.0
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if self.mechanism not in _MECHANISMS:
            raise ValueError(f"Unknown connection mechanism {self.mechanism!r}")
        if (
            not self.role
            or not math.isfinite(self.direction_tolerance)
            or self.direction_tolerance < 0
        ):
            raise ValueError("Port binding needs a role and finite direction tolerance")


@dataclass(frozen=True)
class ConnectionPlan:
    """A topology relation mapped to real terminals and a route strategy."""

    name: str
    left: PortBinding
    right: PortBinding
    route_model: str
    mechanism: str
    topology_edge: tuple[str, str] | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if not self.name or not self.route_model:
            raise ValueError("Connection plans need names and route models")
        if self.mechanism not in _MECHANISMS:
            raise ValueError(f"Unknown plan mechanism {self.mechanism!r}")
        if self.left.mechanism != self.mechanism or self.right.mechanism != self.mechanism:
            raise ValueError("Both plan endpoints must use the plan mechanism")
        if self.left.endpoint == self.right.endpoint:
            raise ValueError("A connection plan needs two distinct endpoints")

    @property
    def endpoints(self) -> tuple[Endpoint, Endpoint]:
        return self.left.endpoint, self.right.endpoint

    def validate(self, design, *, require_opposite_normals=False) -> list[str]:
        """Return physical endpoint errors without mutating the design."""
        errors = []
        terminals = []
        for binding in (self.left, self.right):
            try:
                terminal = design.get_component(binding.endpoint.component).get_terminal(
                    binding.endpoint.terminal
                )
            except (KeyError, ValueError) as exc:
                errors.append(f"{self.name}: {exc}")
                continue
            if terminal.interface != binding.mechanism and not (
                self.mechanism == "field" and terminal.interface.endswith("projection")
            ):
                errors.append(
                    f"{self.name}: {binding.endpoint} is {terminal.interface}, expected {binding.mechanism}"
                )
            if (
                terminal.role
                and terminal.role != binding.role
                and binding.role not in terminal.capabilities
            ):
                errors.append(
                    f"{self.name}: {binding.endpoint} role {terminal.role!r} does not provide {binding.role!r}"
                )
            terminals.append(terminal)
        if len(terminals) == 2:
            if terminals[0].chip != terminals[1].chip and self.mechanism == "electrical":
                errors.append(f"{self.name}: electrical connection crosses chips")
            if require_opposite_normals and terminals[0].chip == terminals[1].chip:
                delta = abs(
                    (terminals[0].direction - terminals[1].direction - 180 + 180) % 360 - 180
                )
                if delta > max(self.left.direction_tolerance, self.right.direction_tolerance):
                    errors.append(f"{self.name}: terminal normals are not opposite")
        return errors


class DeviceProfileRegistry:
    """Name-indexed profile registry used by planners and provider adapters."""

    def __init__(self, profiles: Iterable[DeviceProfile] = ()):
        self._profiles: dict[str, DeviceProfile] = {}
        for profile in profiles:
            self.register(profile)

    def register(self, profile: DeviceProfile) -> DeviceProfile:
        if profile.model in self._profiles:
            raise ValueError(f"Device profile already registered: {profile.model}")
        self._profiles[profile.model] = profile
        return profile

    def get(self, model: str) -> DeviceProfile:
        try:
            return self._profiles[model]
        except KeyError as exc:
            raise KeyError(f"No device profile registered for {model!r}") from exc

    def require(self, model: str, role: str, mechanism: str) -> DeviceProfile:
        profile = self.get(model)
        if not profile.supports(role, mechanism):
            raise ValueError(f"{model}: no {role}/{mechanism} capability")
        return profile

    def models(self) -> tuple[str, ...]:
        return tuple(self._profiles)
