"""Discover upstream Element subclasses without running PCells or importing GUI code."""

import ast
import hashlib
import importlib
import importlib.util
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from edaq.pdk.catalog import PDKElement


def _root(path=""):
    supplied = path or os.environ.get("EDAQ_KQC_SOURCE") or ""
    spec = importlib.util.find_spec("kqcircuits") if not supplied else None
    candidates = [Path(supplied)] if supplied else []
    if not supplied:
        loaded = sys.modules.get("kqcircuits")
        loaded_file = getattr(loaded, "__file__", None) if loaded else None
        if isinstance(loaded_file, str):
            candidates.append(Path(loaded_file).resolve().parent)
        else:
            candidates.append(Path(__file__).resolve().parents[4] / "KQCircuits")
            candidates.append(
                Path(__file__).resolve().parents[4] / "KQCircuits-main/KQCircuits-main"
            )
            if spec:
                if spec.origin:
                    candidates.append(Path(spec.origin).parent)
    for candidate in candidates:
        for package in (candidate, candidate / "klayout_package/python/kqcircuits"):
            if (package / "elements/element.py").is_file():
                return package.resolve()
    raise FileNotFoundError("Install edaq[kqcircuits] or set EDAQ_KQC_SOURCE to KQCircuits")


def _load_kqcircuits(path=""):
    """Load one consistent upstream source for every adapter in this process."""
    root = _root(path)
    loaded = sys.modules.get("kqcircuits")
    if loaded is not None:
        loaded_file = getattr(loaded, "__file__", None)
        if not isinstance(loaded_file, str):
            raise RuntimeError("Loaded KQCircuits package has no source file")
        loaded_root = Path(loaded_file).resolve().parent
        if loaded_root != root:
            raise RuntimeError(
                f"A different KQCircuits source is loaded ({loaded_root}); expected {root}"
            )
        return loaded

    source = str(root.parent)
    if source in sys.path:
        sys.path.remove(source)
    sys.path.insert(0, source)
    package = importlib.import_module("kqcircuits")
    package_file = getattr(package, "__file__", None)
    if not isinstance(package_file, str) or Path(package_file).resolve().parent != root:
        raise RuntimeError("KQCircuits resolved from a different source than the selected catalog")
    return package


def _plain(value):
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "to_s"):
        return {"native_type": type(value).__name__, "value": value.to_s()}
    return str(value)


class KQCatalog:
    """All source-defined PCells, including chips, junctions and test structures.

    Structural bases remain visible with an explicit abstract flag. Static OAS
    resources and layer configurations belong to the source manifest too.
    """

    _required_resources = ("util/font_polygons.oas",)

    def __init__(self, path=""):
        self.root = _root(path)
        candidates = []
        for category in ("elements", "qubits", "junctions", "chips", "test_structures"):
            for path in sorted((self.root / category).rglob("*.py")):
                for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
                    if isinstance(node, ast.ClassDef) and node.name != "Element":
                        candidates.append(
                            (
                                path,
                                category,
                                node.name,
                                [ast.unparse(b).split(".")[-1] for b in node.bases],
                            )
                        )
        known = {"Element"}
        self.elements = {}
        self.abstract_elements = set()
        while candidates:
            remaining = []
            for path, category, name, bases in candidates:
                if not set(bases) & known:
                    remaining.append((path, category, name, bases))
                    continue
                relative = path.relative_to(self.root).with_suffix("")
                identifier = "kqc." + ".".join((*relative.parts[:-1], name))
                self.elements[identifier] = PDKElement(
                    identifier,
                    category,
                    "pcell",
                    str(path),
                    "kqcircuits." + ".".join(relative.parts),
                    name,
                )
                source = ast.parse(path.read_text(encoding="utf-8-sig"))
                declaration = next(
                    node
                    for node in source.body
                    if isinstance(node, ast.ClassDef) and node.name == name
                )
                description = (ast.get_docstring(declaration) or "").lower()
                if (
                    description.startswith("base ")
                    or "without actual produce function" in description
                ):
                    self.abstract_elements.add(identifier)
                known.add(name)
            if len(remaining) == len(candidates):
                break
            candidates = remaining

    def require(self, identifier):
        """Resolve a stable source identifier; unknown names are errors."""
        try:
            return self.elements[identifier]
        except KeyError as exc:
            raise ValueError(f"Unknown KQCircuits element {identifier!r}") from exc

    def component_class(self, identifier):
        """Load the selected source and reject mixed upstream installations."""
        element = self.require(identifier)
        _load_kqcircuits(self.root)
        return getattr(importlib.import_module(element.module), element.class_name)

    def parameters(self, identifier):
        """Native inherited parameter defaults, units, choices and descriptions."""
        cls = self.component_class(identifier)
        cls()  # Upstream adds subtype parameters during declaration construction.
        return {
            k: {
                "default": _plain(p.default),
                "description": p.description,
                "type": p.data_type,
                **_plain(p.kwargs),
            }
            for k, p in cls.get_schema().items()
        }

    def create(self, identifier, *, session=None, name=None, **options):
        """Build a native PCell; options use upstream micrometres and KLayout types."""
        from .runtime import KQSession

        return (session or KQSession(self)).create(identifier, name=name, options=options)

    def profile(self, identifier, *, options=None):
        """Inspect real ports; directionless reference markers remain field interfaces."""
        from edaq.interfaces import DeviceProfile

        native = self.create(identifier, **(options or {}))
        element = self.require(identifier)
        ports = native.ports()
        return DeviceProfile(
            identifier,
            "qubit" if element.category == "qubits" else "other",
            terminal_roles={p["name"]: (p["interface"],) for p in ports},
            mechanisms=frozenset(p["interface"] for p in ports),
            qualification="unqualified",
            metadata={
                "native": True,
                "faces": sorted({p["chip"] for p in ports}),
                "source": element.source,
                "units": "um",
                "reference_points": native.reference_points(),
                "calibrated": False,
            },
        )

    def manifest(self):
        """Fingerprint PCell code, layer decks and static GDS/OAS dependencies."""
        resources = {
            p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(self.root.rglob("*"))
            if p.is_file() and p.suffix in {".py", ".oas", ".gds", ".lyp", ".json"}
        }
        missing = [name for name in self._required_resources if not (self.root / name).is_file()]
        return {
            "schema_version": 1,
            "root": str(self.root),
            "elements": [asdict(e) for e in self.elements.values()],
            "resources_sha256": resources,
            "missing_required_resources": missing,
            "fabrication_released": False,
        }

    def validate_all(self):
        """Build every default PCell and distinguish generated, reference-only and abstract entries."""
        from .runtime import KQSession

        session = KQSession(self)
        entries = []
        for index, identifier in enumerate(self.elements, 1):
            try:
                cell = session.create(identifier, name=f"__audit_{index}")
                geometry = cell.geometry()
                ports = cell.ports()
                references = cell.reference_points()
                status = "generated" if geometry or ports else "reference_only"
                entries.append(
                    {
                        "identifier": identifier,
                        "status": status,
                        "geometry_rows": len(geometry),
                        "ports": len(ports),
                        "reference_points": len(references),
                    }
                )
            except Exception as exc:
                entries.append(
                    {
                        "identifier": identifier,
                        "status": "abstract" if identifier in self.abstract_elements else "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
        counts = {
            status: sum(entry["status"] == status for entry in entries)
            for status in ("generated", "reference_only", "abstract", "failed")
        }
        missing = [name for name in self._required_resources if not (self.root / name).is_file()]
        return {
            "source_root": str(self.root),
            "total": len(entries),
            "counts": counts,
            "source_resource_errors": missing,
            "passed": counts["failed"] == 0 and not missing,
            "fabrication_released": False,
            "elements": entries,
        }

    def write_manifest(self, path):
        """Save catalog and source hashes as JSON."""
        Path(path).write_text(json.dumps(self.manifest(), indent=2), encoding="utf-8")
