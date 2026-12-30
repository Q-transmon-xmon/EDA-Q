"""Process contracts. Public dimensions are metres; geometry is on a 1 nm grid.

Providers own fabrication primitives. Technology owns rules and mask semantics.
A backend must explicitly support the technology grid before constructing geometry.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class CPWProfile:
    width: float
    gap: float
    radius: float

    def __post_init__(self):
        if any(not math.isfinite(v) or v <= 0 for v in (self.width, self.gap, self.radius)):
            raise ValueError("CPW dimensions must be finite and positive")


@dataclass(frozen=True)
class ProcessRules:
    min_width: float = 3e-6
    min_space: float = 6e-6
    grid: float = 1e-9
    capacitive_gap: float = 12e-6

    def __post_init__(self):
        if any(
            not math.isfinite(v) or v <= 0
            for v in (self.min_width, self.min_space, self.grid, self.capacitive_gap)
        ):
            raise ValueError("Process rules must be finite and positive")


@dataclass(frozen=True)
class MaskLayer:
    layer: int
    datatype: int = 0
    polarity: str = "positive"

    def __post_init__(self):
        for label, value in (("layer", self.layer), ("datatype", self.datatype)):
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 65535:
                raise ValueError(f"Mask {label} must be an integer from 0 to 65535")
        if self.polarity not in {"positive", "negative"}:
            raise ValueError("Unknown mask polarity")


@dataclass(frozen=True)
class Technology:
    name: str
    rules: ProcessRules
    cpw: dict[str, CPWProfile]
    layers: dict[str, MaskLayer]
    effective_permittivity: float = 6.345
    supported_models: frozenset[str] = field(default_factory=frozenset)
    status: str = "engineering_review"
    bonding_layers: dict[str, dict[str, MaskLayer]] = field(default_factory=dict)

    def require_model(self, model):
        if model not in self.supported_models:
            raise ValueError(f"PDK {self.name!r} does not support model {model!r}")

    def profile(self, role):
        try:
            return self.cpw[role]
        except KeyError as exc:
            raise ValueError(f"PDK {self.name!r} has no CPW profile for {role!r}") from exc

    def __post_init__(self):
        if not math.isfinite(self.effective_permittivity) or self.effective_permittivity <= 0:
            raise ValueError("Effective permittivity must be finite and positive")
        if "base_metal" not in self.layers:
            raise ValueError("Technology requires a base_metal mask")
        physical = [(v.layer, v.datatype) for v in self.layers.values()]
        if len(set(physical)) != len(physical):
            raise ValueError("Process mask layers must have distinct mappings")
        for profile in self.cpw.values():
            if profile.width < self.rules.min_width or profile.gap < self.rules.min_space:
                raise ValueError("CPW profile violates the process width/space rules")


@runtime_checkable
class PDKProvider(Protocol):
    technology: Technology

    def provenance(self) -> dict: ...


def require_backend(provider):
    # The existing integer geometry kernel is deliberately explicit about this limit.
    if abs(provider.technology.rules.grid - 1e-9) > 1e-15:
        raise ValueError("The KLayout geometry backend currently requires a 1 nm process grid")


def require_primitives(provider, *names: str) -> None:
    """Require only fabrication primitives used by the selected device adapter."""
    supplied = getattr(provider, "primitives", None)
    missing = [
        name
        for name in names
        if (
            not callable(getattr(provider, name, None))
            or supplied is not None
            and name not in supplied
        )
    ]
    if missing:
        raise ValueError(f"PDK {provider.technology.name!r} lacks primitives: {', '.join(missing)}")
