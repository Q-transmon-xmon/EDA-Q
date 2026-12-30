"""Catalog of factories and cross-sections registered by quantum-rf-pdk."""

from __future__ import annotations

import hashlib
import inspect
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from importlib import import_module
from pathlib import Path
from threading import RLock
from typing import Any

from edaq.pdk.catalog import PDKElement

_NATIVE_LOCK = RLock()
_RESOURCE_SUFFIXES = {
    ".py",
    ".yaml",
    ".yml",
    ".lyt",
    ".lyp",
    ".lydrc",
    ".drc",
    ".lym",
    ".json",
    ".gds",
    ".oas",
    ".gsch",
    ".csv",
    ".svg",
}


@contextmanager
def _activate(native):
    # GDSFactory 9.51 has a process-global PDK and no deactivation API.
    from gdsfactory import pdk

    with _NATIVE_LOCK:
        previous = pdk._ACTIVE_PDK
        if previous is native:
            yield
            return
        kcl = pdk.kf.kcl
        layers, infos, dbu = kcl.layers, kcl.infos, kcl.dbu
        native.activate(force=True)
        try:
            yield
        finally:
            if previous is None:
                pdk._ACTIVE_PDK = None
                kcl.layers, kcl.infos = layers, infos
                if kcl.dbu != dbu:
                    kcl.layout.dbu = dbu
            else:
                previous.activate(force=True)


def _source_hashes(root):
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix.lower() in _RESOURCE_SUFFIXES
    }


def _factory_source(factory, root):
    target = factory.func if isinstance(factory, partial) else factory
    if getattr(target, "__module__", "").startswith("qpdk.") and (
        path := inspect.getsourcefile(target)
    ):
        return str(Path(path).resolve())
    return str(root / "__init__.py")


def _parameters(factory) -> dict:
    return {
        name: {
            "type": (
                inspect.formatannotation(param.annotation)
                if param.annotation is not inspect.Parameter.empty
                else None
            ),
            "required": param.default is inspect.Parameter.empty,
            **({"default": param.default} if param.default is not inspect.Parameter.empty else {}),
        }
        for name, param in inspect.signature(factory).parameters.items()
        if param.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
    }


class QPDKCatalog:
    """Discover the installed upstream PDK without building its factory defaults."""

    def __init__(self, path=""):
        try:
            module = import_module("qpdk")
        except ModuleNotFoundError as exc:
            if exc.name != "qpdk":
                raise
            raise ImportError("Install EDA-Q with edaq[qpdk] on Python 3.12–3.14") from exc
        if module.__file__ is None:
            raise ImportError("QPDK package has no process resource directory")
        self.root = Path(module.__file__).resolve().parent
        if path:
            requested = Path(path).resolve()
            if self.root not in (
                requested,
                requested / "qpdk",
                requested / "quantum-rf-pdk-main/qpdk",
            ):
                raise ValueError(
                    f"QPDK was imported from {self.root}. Install the requested checkout "
                    "in editable mode in this environment before selecting its path"
                )
        self._native = module.PDK
        self._factories = dict(self._native.cells)
        self._cross_sections = dict(self._native.cross_sections)
        self.elements = {
            name: PDKElement(
                name,
                getattr(factory, "__module__", "").rsplit(".", 1)[-1] or "cells",
                "transform" if name == "transform_component" else "pcell",
                _factory_source(factory, self.root),
                getattr(factory, "__module__", ""),
                name,
            )
            for name, factory in sorted(self._factories.items())
        }
        self._resources = _source_hashes(self.root)

    @property
    def cross_sections(self) -> tuple[str, ...]:
        """Names accepted by the original routing and extrusion factories."""
        return tuple(sorted(self._cross_sections))

    def require(self, identifier: str) -> PDKElement:
        """Resolve the upstream factory name with a catalog-specific error."""
        try:
            return self.elements[identifier]
        except KeyError as exc:
            raise ValueError(f"Unknown QPDK cell {identifier!r}") from exc

    def parameters(self, identifier: str) -> dict:
        """Return Python parameter names, types, defaults and required flags."""
        self.require(identifier)
        return _parameters(self._factories[identifier])

    def create(self, identifier, **parameters) -> Any:
        """Build native layout in micrometres with the upstream factory."""
        element = self.require(identifier)
        factory = self._factories[identifier]
        inspect.signature(factory).bind(**parameters)
        with _activate(self._native):
            if element.kind == "transform":
                # This upstream helper mutates its argument. Preserve cached PCells.
                parameters["component"] = self._native.get_component(parameters["component"]).dup()
                if isinstance(parameters["transform"], (list, tuple)):
                    transform = import_module("klayout.db").DCplxTrans
                    parameters["transform"] = transform(*parameters["transform"])
            return factory(**parameters)

    def cross_section(self, name, **parameters) -> Any:
        """Instantiate a registered cross-section with native micrometre options."""
        try:
            factory = self._cross_sections[name]
        except KeyError as exc:
            raise ValueError(f"Unknown QPDK cross-section {name!r}") from exc
        with _activate(self._native):
            return factory(**parameters)

    def manifest(self) -> dict:
        """Return the native catalog and process resources used for locking."""
        return {
            "schema_version": 1,
            "root": str(self.root),
            "elements": [asdict(e) for e in self.elements.values()],
            "cross_sections": list(self.cross_sections),
            "resources_sha256": dict(self._resources),
        }
