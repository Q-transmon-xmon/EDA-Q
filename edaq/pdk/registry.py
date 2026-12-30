"""Discover installed layout project adapters through the edaq.project_backends group."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from importlib import import_module, metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from edaq.core import Design
    from edaq.topology import TopologyGraph


@dataclass(frozen=True)
class ProjectBackend:
    """Hooks supplied by an independently installed project backend.

    An entry point named for the recipe's backend must resolve to an instance.
    validate(spec, graph, schema_version) checks the complete profile, including
    any required or unknown fields, and raises ValueError for invalid input.
    provider(path) resolves the PDK, exposing its technology dataclass and
    provenance() with provider, root and resources_sha256 (or sha256).
    export(name, graph, spec, provider, output) returns a Design and die map.
    With output=None it only builds the editable design. Otherwise it writes
    GDS and OASIS and describes each die's files, cell, size_m and conductors
    for the independent connectivity verifier.

    Optional run_drc(layout_path, report_path, *, pdk_path, executable, cell,
    size_m) runs the backend's deck on one die and returns passed and status.
    The project supplies the provider's root as pdk_path.
    """

    provider: Callable[[str | Path], Any]
    export: Callable[[str, TopologyGraph, dict, Any, Path | None], tuple[Design, dict]]
    validate: Callable[[dict, TopologyGraph, int], None]
    run_drc: Callable[..., dict] | None = None

    def __post_init__(self):
        for name in ("provider", "export", "validate"):
            if not callable(getattr(self, name)):
                raise TypeError(f"Project backend {name} hook must be callable")
        if self.run_drc is not None and not callable(self.run_drc):
            raise TypeError("Project backend run_drc hook must be callable")


def _native(module, name):
    def invoke(*args, **kwargs):
        return getattr(import_module(module), name)(*args, **kwargs)

    return invoke


def _validate_builtin(spec, graph, schema_version, *, fields, v2_fields):
    allowed = {"backend", "pitch_m", "pdk_revision"} | fields
    if schema_version == 2:
        allowed |= v2_fields
    if unknown := spec.keys() - allowed:
        raise ValueError(f"Unsupported {spec['backend']} profile field(s): {sorted(unknown)}")
    pitch = spec.get("pitch_m")
    if type(pitch) not in (float, int) or not math.isfinite(pitch) or pitch <= 0:
        raise ValueError("Profile pitch_m must be a finite positive length")
    if set(spec.get("devices", {})) - set(graph.nodes):
        raise ValueError("Profile device override refers to an unknown topology node")


_PROJECT = "edaq.layout.project"
_GROUP = "edaq.project_backends"


def _reference_provider(path):
    from .providers import ReferenceTestProvider

    if path:
        raise ValueError("The analytic reference process has no external PDK directory")
    return ReferenceTestProvider()


_BUILTINS = {
    # Same dual-die assembly and mask interface, no fabrication or junction primitives.
    "reference": ProjectBackend(
        provider=_reference_provider,
        export=_native(_PROJECT, "_export_qfoundry"),
        validate=partial(
            _validate_builtin,
            fields={"model", "coupler", "devices", "routing"},
            v2_fields={"couplings", "placement_m"},
        ),
    ),
    "qfoundry": ProjectBackend(
        provider=_native("edaq.pdk.providers", "QFoundryProvider"),
        export=_native(_PROJECT, "_export_qfoundry"),
        validate=partial(
            _validate_builtin,
            fields={"model", "coupler", "devices", "routing"},
            v2_fields={"couplings", "placement_m", "ground_bumps"},
        ),
        run_drc=_native("edaq.pdk.drc", "run_qfoundry_drc"),
    ),
    "metal": ProjectBackend(
        provider=_native("edaq.pdk.metal", "MetalProvider"),
        export=_native(_PROJECT, "_export_metal"),
        validate=partial(
            _validate_builtin,
            fields={"model", "devices", "coupler_options"},
            v2_fields={"strategy", "package_layout", "pad_pitch_m"},
        ),
    ),
    "qpdk": ProjectBackend(
        provider=_native("edaq.pdk.qpdk", "QPDKProvider"),
        export=_native("edaq.pdk.qpdk._project", "_export"),
        validate=_native("edaq.pdk.qpdk._project", "_validate"),
        run_drc=_native("edaq.pdk.qpdk", "run_qpdk_drc"),
    ),
    "kqcircuits": ProjectBackend(
        provider=_native("edaq.pdk.kqcircuits", "KQProvider"),
        export=_native(_PROJECT, "_export_kqcircuits"),
        validate=partial(
            _validate_builtin,
            fields={"devices", "edge_ports", "chip_size_m", "role"},
            v2_fields={"model", "route_constraints", "keepouts", "matched_groups", "terminations"},
        ),
    ),
}


def project_backend_names() -> tuple[str, ...]:
    """List built-in and installed backend names without importing adapter modules."""
    return tuple(sorted(_BUILTINS.keys() | {e.name for e in metadata.entry_points(group=_GROUP)}))


def get_project_backend(name: str) -> ProjectBackend:
    """Resolve exactly one adapter for a name from a project profile."""
    if not isinstance(name, str) or not name:
        raise ValueError("Project backend must be a nonempty string")
    entries = list(metadata.entry_points(group=_GROUP, name=name))
    if name == "qpdk":
        # Accept installations carrying the legacy bundled entry point.
        entries = [entry for entry in entries if entry.value != "edaq_quantum_rf.plugin:backend"]
    if len(entries) + (name in _BUILTINS) > 1:
        raise ValueError(f"Multiple project backends registered for {name!r}")
    if entries:
        backend = entries[0].load()
        if not isinstance(backend, ProjectBackend):
            raise TypeError(f"Entry point {name!r} must export a ProjectBackend instance")
        return backend
    if name in _BUILTINS:
        return _BUILTINS[name]
    raise ValueError(f"Unknown project backend {name!r}. Install its {_GROUP} adapter")
