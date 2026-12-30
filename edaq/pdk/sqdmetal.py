"""Optional SQDMetal QComponent catalog for the native Metal geometry adapter."""

import ast
import hashlib
import importlib
import importlib.util
import os
import sys
from dataclasses import replace
from functools import cache
from pathlib import Path

from edaq.pdk.catalog import PDKElement
from edaq.pdk.metal import MetalCatalog, MetalProvider


def _source_root(path):
    selected = path or os.environ.get("EDAQ_SQDMETAL_SOURCE")
    if selected:
        roots = [Path(selected), Path(selected) / "SQDMetal"]
    else:
        spec = importlib.util.find_spec("SQDMetal")
        roots = [Path(spec.origin).parent] if spec and spec.origin else []
    for root in roots:
        if (root / "Comps" / "Xmon.py").is_file():
            return root.resolve()
    raise FileNotFoundError("Set EDAQ_SQDMETAL_SOURCE to an SQDMetal checkout or install SQDMetal")


def _discover(root):
    elements = {}
    for path in sorted((root / "Comps").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        # Native QComponent subclasses can inherit an earlier class in the
        # file or import a concrete base from Metal's qlibrary.
        bases = {"QComponent", "QRoute", "BaseQubit"}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "qiskit_metal.qlibrary"
            ):
                bases.update(alias.asname or alias.name for alias in node.names)
            if isinstance(node, ast.ClassDef) and any(
                ast.unparse(b).split(".")[-1] in bases for b in node.bases
            ):
                bases.add(node.name)
                if node.name.startswith("_"):
                    continue
                identifier = f"sqdmetal.{path.stem}.{node.name}"
                elements[identifier] = PDKElement(
                    identifier,
                    path.stem,
                    "qcomponent",
                    str(path),
                    f"SQDMetal.Comps.{path.stem}",
                    node.name,
                )
    return elements


@cache
def _component_module(module_name, path, root):
    # The upstream package initializer imports PALACE and visualization.
    # Independent component modules can run directly from their own source.
    # Modules using SQDMetal internals use its normal Python package imports.
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    internal = any(
        isinstance(n, ast.ImportFrom)
        and (n.level or (n.module or "").startswith("SQDMetal"))
        or isinstance(n, ast.Import)
        and any(a.name.startswith("SQDMetal") for a in n.names)
        for n in ast.walk(tree)
    )
    if not internal:
        key = "_edaq_sqdmetal_" + hashlib.sha256(str(path).encode()).hexdigest()
        spec = importlib.util.spec_from_file_location(key, path)
        if spec is None:
            raise ImportError(f"Could not load SQDMetal component file {path}")
        module = importlib.util.module_from_spec(spec)
        # Read native code directly so this path requires no writable checkout.
        exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
        return module
    loaded = sys.modules.get("SQDMetal")
    if loaded is not None and Path(loaded.__file__ or "").resolve().parent != root:
        raise RuntimeError("Loaded SQDMetal differs from the selected checkout")
    if str(root.parent) not in sys.path:
        sys.path.insert(0, str(root.parent))
    module = importlib.import_module(module_name)
    if Path(module.__file__ or "").resolve() != path:
        raise RuntimeError("SQDMetal component resolved from another checkout")
    return module


class _SQDMetalCatalog(MetalCatalog):
    def __init__(self, root, metal_catalog):
        self.root = metal_catalog.root
        self.sqdmetal_root = root
        self.elements = {**metal_catalog.elements, **_discover(root)}

    def component_class(self, identifier):
        if not identifier.startswith("sqdmetal."):
            return super().component_class(identifier)
        import qiskit_metal
        from qiskit_metal.qlibrary.core import QComponent

        if Path(qiskit_metal.__file__).resolve().parent != self.root:
            raise RuntimeError("Loaded Metal package differs from the selected runtime")
        element = self.require(identifier)
        module = _component_module(element.module, Path(element.source), self.sqdmetal_root)
        cls = getattr(module, element.class_name)
        if not issubclass(cls, QComponent):
            raise TypeError(f"{identifier} must implement the native Metal component contract")
        return cls


class SQDMetalProvider(MetalProvider):
    """Combine SQDMetal source devices with a Metal runtime and its default or supplied process.

    path selects the SQDMetal checkout, metal_path selects the active Metal source.
    Inspect catalog.elements, then use MetalLayout or catalog.create for native devices.
    """

    def __init__(self, path="", *, metal_path="", technology=None):
        root = _source_root(path)
        self._sqdmetal_root = root
        super().__init__(metal_path, technology=technology)
        # Extend the selected Metal catalog so SQDMetal's dependency-bearing
        # QComponents can share a real design with Metal launchers and routes.
        self.catalog = _SQDMetalCatalog(root, self.catalog)
        if technology is None:
            self.technology = replace(
                self.technology,
                name="SQDMetal_Defaults",
                supported_models=frozenset(self.catalog.elements),
            )
        resources = sorted(root.rglob("*.py"))
        project = root.parent / "pyproject.toml"
        if project.is_file():
            resources.append(project)
        self._sqdmetal_sources = {
            p.relative_to(root.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in resources
        }

    def provenance(self):
        """Fingerprint the SQDMetal package and the selected Metal runtime independently."""
        return {
            **super().provenance(),
            "component_source": "SQDMetal + Qiskit/Quantum Metal",
            "sqdmetal_root": str(self._sqdmetal_root),
            "additional_sources_sha256": {"sqdmetal": dict(self._sqdmetal_sources)},
        }
