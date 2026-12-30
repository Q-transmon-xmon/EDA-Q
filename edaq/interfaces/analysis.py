"""Versioned, unit-aware calculation exchange shared by design and solver modules."""

import copy
import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

import pint

_units = pint.UnitRegistry()


class BackendUnavailable(RuntimeError):  # noqa: N818 - public capability exception
    """Requested capability has no configured implementation."""


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str

    def __post_init__(self):
        if not math.isfinite(self.value):
            raise ValueError("Calculation quantities must be finite")
        _units.Unit(self.unit)

    def to(self, unit):
        converted = _units.Quantity(self.value, self.unit).to(unit)
        return Quantity(float(converted.magnitude), unit)


def content_revision(payload):
    def canonical(value):
        if isinstance(value, (set, frozenset)):
            return sorted(value)
        if isinstance(value, Path):
            return str(value)
        raise TypeError(f"Unsupported revision value: {type(value).__name__}")

    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), default=canonical, allow_nan=False
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class AnalysisContext:
    subject: str
    revision: str
    process: str

    @classmethod
    def for_topology(cls, topology, pdk):
        return cls(
            "topology", content_revision(topology_snapshot(topology, pdk)), pdk.technology.name
        )

    @classmethod
    def for_layout(cls, design):
        model = layout_snapshot(design)
        return cls(design.name, content_revision(model), model["technology"]["name"])


def topology_snapshot(topology, pdk):
    return {
        "topology": asdict(topology),
        "technology": asdict(pdk.technology),
        "provenance": pdk.provenance(),
    }


def layout_snapshot(design):
    """Self-contained physical inputs for solver adapters; geometry uses WKB in metres."""
    geometry = [
        {
            "component": row.component_name,
            "layer": row.layer,
            "chip": row.chip,
            "subtract": bool(row.subtract),
            "wkb": row.geometry.wkb_hex,
        }
        for row in design.geometry.polygons.itertuples()
        if not row.helper
    ]
    payload = {
        "topology": design.metadata.get("topology"),
        "placement": design.metadata.get("placement"),
        "chips": design.chips,
        "variables": design.variables,
        "components": {
            name: {
                "class": f"{type(component).__module__}.{type(component).__qualname__}",
                "options": component.options,
                "terminals": {n: asdict(t) for n, t in component.terminals.items()},
                **(
                    {"native_model": component.analysis_model}
                    if hasattr(component, "analysis_model")
                    else {}
                ),
            }
            for name, component in design.components.items()
        },
        "connectivity": {
            "nets": {n: asdict(v) for n, v in design.connectivity.nets.items()},
            "capacitive_links": {
                n: asdict(v) for n, v in design.connectivity.capacitive_links.items()
            },
            "field_links": {n: asdict(v) for n, v in design.connectivity.field_links.items()},
        },
        "coordinate_unit": "m",
        "packaging": {
            "policy": design.metadata.get("ground_bump_policy"),
            "bumps_um": design.metadata.get("ground_bumps_um"),
            "ground_contact_plan": design.metadata.get("ground_contact_plan"),
        },
        "geometry": geometry,
        "unresolved_paths": [
            {
                "chip": row.chip,
                "layer": row.layer,
                "component": row.component_name,
                "wkb": row.geometry.wkb_hex,
            }
            for row in design.geometry.paths.itertuples()
            if not getattr(row, "helper", False)
        ],
        "helper_geometry": [
            {"chip": row.chip, "layer": row.layer, "wkb": row.geometry.wkb_hex}
            for row in design.geometry.polygons.itertuples()
            if row.helper
        ],
        "technology": (
            asdict(design.pdk.technology)
            if design.pdk is not None
            else {"name": "user_layout", "layers": {}, "status": "unspecified"}
        ),
        "provenance": design.pdk.provenance() if design.pdk is not None else {"provider": None},
    }
    return copy.deepcopy(payload)


@dataclass(frozen=True)
class CalculationRequest:
    operation: str
    context: AnalysisContext
    inputs: dict[str, Quantity] = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    schema_version: int = 1
    model: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.operation or not isinstance(self.context, AnalysisContext):
            raise ValueError("Calculation request needs an operation and design context")
        if any(not isinstance(value, Quantity) for value in self.inputs.values()):
            raise TypeError("Calculation inputs must declare physical units")

    @property
    def identity(self):
        return content_revision(asdict(self))


@dataclass(frozen=True)
class CalculationResult:
    request_id: str
    context: AnalysisContext
    outputs: dict[str, Quantity]
    backend: str
    evidence: dict = field(default_factory=dict)
    schema_version: int = 1


class CalculationBackend(Protocol):
    name: str
    operations: frozenset[str]

    def evaluate(self, request: CalculationRequest) -> CalculationResult: ...


class CalculationService:
    def __init__(self, backends=()):
        self._operations = {}
        for backend in backends:
            self.register(backend)

    def register(self, backend):
        if not backend.name or not backend.operations:
            raise ValueError("Backend must declare its name and supported operations")
        if set(backend.operations) & self._operations.keys():
            raise ValueError("Calculation operation already registered")
        self._operations.update({operation: backend for operation in backend.operations})

    def capabilities(self):
        return {op: backend.name for op, backend in self._operations.items()}

    def evaluate(self, request):
        if request.schema_version != 1:
            raise ValueError("Unsupported calculation request schema")
        if request.operation not in self._operations:
            raise BackendUnavailable(f"No backend configured for {request.operation!r}")
        identity = request.identity
        result = self._operations[request.operation].evaluate(request)
        if not isinstance(result, CalculationResult):
            raise TypeError("Backend must return CalculationResult")
        if (
            request.identity != identity
            or result.context != request.context
            or result.request_id != identity
            or result.schema_version != request.schema_version
        ):
            raise ValueError("Calculation result belongs to another request or design revision")
        if any(not isinstance(value, Quantity) for value in result.outputs.values()):
            raise TypeError("Calculation outputs must declare physical units")
        if result.backend != self._operations[request.operation].name:
            raise ValueError("Calculation result backend provenance does not match")
        return result
