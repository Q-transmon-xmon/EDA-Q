"""Source-discovered Metal QComponents. Discovery does not import GUI/solvers."""

import ast
import hashlib
import importlib
import importlib.util
import json
import os
from dataclasses import asdict
from pathlib import Path

from edaq.pdk.catalog import PDKElement


def _internal_links(class_name, pins):
    # Source-reviewed native electrode relations. This is not inferred from a
    # directory/category, and supplies no fitted capacitance or inductance.
    declarations = {
        "CapNInterdigital": (("north_end", "south_end", "capacitive"),),
        "Cap3Interdigital": (("a", "b", "capacitive"),),
        "CapFingerInFrame": (("frame", "finger", "capacitive"),),
        "CapNInterdigitalTee": (("prime_start", "second_end", "capacitive"),),
        "CoupledLineTee": (("prime_start", "second_end", "field"),),
    }
    return tuple(
        {"left": a, "right": b, "mechanism": mechanism, "calibrated": False}
        for a, b, mechanism in declarations.get(class_name, ())
        if {a, b} <= set(pins)
    )


def source_root(path=""):
    if path or os.environ.get("EDAQ_METAL_SOURCE"):
        candidates = [Path(path or os.environ["EDAQ_METAL_SOURCE"])]
    else:
        spec = importlib.util.find_spec("qiskit_metal")
        candidates = [Path(spec.origin).parent] if spec and spec.origin else []
        candidates.append(Path(__file__).resolve().parents[4] / "qiskit-metal")
    for candidate in candidates:
        for package in (candidate, candidate / "src/qiskit_metal", candidate / "qiskit_metal"):
            if (package / "qlibrary/core/base.py").is_file():
                return package.resolve()
    raise FileNotFoundError("Install quantum-metal or set EDAQ_METAL_SOURCE to its source checkout")


def plain(value):
    """Normalize upstream Dict, numpy values and nested options for JSON evidence."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return [plain(v) for v in sorted(value)]
    if hasattr(value, "tolist"):
        return plain(value.tolist())
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class MetalCatalog:
    def __init__(self, path=""):
        self.root = source_root(path)
        candidates = []
        for path in sorted((self.root / "qlibrary").rglob("*.py")):
            relative = path.relative_to(self.root / "qlibrary")
            if relative.parts[0] == "core" or path.name.startswith("_"):
                continue
            for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
                if isinstance(node, ast.ClassDef):
                    candidates.append(
                        (
                            path,
                            relative,
                            node.name,
                            [ast.unparse(b).split(".")[-1] for b in node.bases],
                        )
                    )
        known = {"QComponent", "BaseQubit", "QRoute"}
        self.elements = {}
        while candidates:
            remaining = []
            for path, relative, name, bases in candidates:
                if not set(bases) & known:
                    remaining.append((path, relative, name, bases))
                    continue
                identifier = "metal." + ".".join((*relative.parts[:-1], name))
                self.elements[identifier] = PDKElement(
                    identifier,
                    relative.parts[0],
                    "qcomponent",
                    str(path),
                    "qiskit_metal." + ".".join(path.relative_to(self.root).with_suffix("").parts),
                    name,
                )
                known.add(name)
            if len(remaining) == len(candidates):
                break
            candidates = remaining

    def require(self, identifier):
        try:
            return self.elements[identifier]
        except KeyError as exc:
            raise ValueError(f"Unknown Metal element {identifier!r}") from exc

    def component_class(self, identifier):
        from ._dependency import require_quantum_metal

        require_quantum_metal()
        element = self.require(identifier)
        import qiskit_metal

        if Path(qiskit_metal.__file__).resolve().parent != self.root:
            raise RuntimeError(
                "Loaded Metal package differs from the selected source; use a new process"
            )
        return getattr(importlib.import_module(element.module), element.class_name)

    def parameters(self, identifier):
        from .runtime import MetalSession

        session = MetalSession(self)
        return plain(self.component_class(identifier).get_template_options(session.design))

    def profile(self, identifier, *, options=None):
        """Describe native pins without inventing v4 functional roles.

        Pin names are structural data. A caller still has to bind a pin to a
        v4 role such as readout or coupling before a layout planner can use it.
        """
        from edaq.interfaces import DeviceProfile

        from .runtime import MetalSession

        element = self.require(identifier)
        selected_options = dict(options or {})
        cls = self.component_class(identifier)
        # QRoute components resolve their pins from other components in the
        # shared DesignPlanar.  A profile still needs real upstream pins so it
        # can report the route's actual terminal geometry; it must not infer a
        # route shape from an empty/default pin_inputs mapping.
        if any(base.__name__ == "QRoute" for base in cls.__mro__):
            import numpy as np

            session = MetalSession(self)
            for name, pos_x, orientation in (
                ("__profile_left", -1.5, 0),
                ("__profile_right", 1.5, 180),
            ):
                session.create(
                    "metal.terminations.LaunchpadWirebond",
                    name=name,
                    options={"pos_x": pos_x, "orientation": orientation},
                )
            selected_options.setdefault(
                "pin_inputs",
                {
                    "start_pin": {"component": "__profile_left", "pin": "tie"},
                    "end_pin": {"component": "__profile_right", "pin": "tie"},
                },
            )
            if element.class_name == "RouteMeander":
                selected_options.setdefault("total_length", "8mm")
            if element.class_name in {"RouteAnchors", "RouteMixed"}:
                selected_options.setdefault("anchors", {0: np.array([0.0, 0.5])})
            artifact = session.create(
                identifier, name="__profile_subject", options=selected_options
            )
        else:
            artifact = self.create(identifier, **selected_options)
        pins = artifact.ports()
        roles = {pin["name"]: ("electrical",) for pin in pins}
        internal = _internal_links(element.class_name, roles)
        metadata = {
            "native": True,
            "category": element.category,
            "source": element.source,
            "pins": tuple(pin["name"] for pin in pins),
            "units": artifact.metadata()["native_unit"],
        }
        if element.class_name == "CapNInterdigital" and {"north_end", "south_end"} <= set(roles):
            internal = ({"left": "north_end", "right": "south_end", "mechanism": "capacitive"},)
            metadata["internal_relation"] = (
                "two electrical electrodes with an internal finger capacitor"
            )
        if element.class_name == "ReadoutResFC":
            metadata["coupling_region"] = "cppatch"
        if element.class_name in {"TunableCoupler01", "TunableCoupler02"}:
            metadata["warning"] = (
                "Upstream model requires a dedicated coupler adapter and process qualification"
            )
        qualification = (
            "geometry"
            if element.class_name
            in {
                "TransmonPocket6",
                "TransmonCross",
                "TransmonStar",
                "CapNInterdigital",
                "ReadoutResFC",
                "PolylineCPW",
            }
            else "unqualified"
        )
        kind = {
            "qubits": "qubit",
            "couplers": "coupler",
            "resonators": "resonator",
            "tlines": "route",
            "terminations": "termination",
        }.get(element.category, "other")
        return DeviceProfile(
            identifier,
            kind,
            terminal_roles=roles,
            internal_links=internal,
            mechanisms=frozenset({"electrical"}),
            qualification=qualification,
            metadata=metadata,
        )

    def create(self, identifier, *, session=None, name=None, **options):
        from .runtime import MetalSession

        return (session or MetalSession(self)).create(identifier, name=name, options=options)

    def manifest(self):
        resources = {
            str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(self.root.rglob("*.py"))
        }
        project = self.root.parents[1] / "pyproject.toml"
        if not project.exists():
            project = self.root.parent / "pyproject.toml"
        return {
            "schema_version": 1,
            "root": str(self.root),
            "source_project": str(project),
            "source_project_sha256": (
                hashlib.sha256(project.read_bytes()).hexdigest() if project.exists() else None
            ),
            "elements": [
                asdict(e) for e in sorted(self.elements.values(), key=lambda e: e.identifier)
            ],
            "resources_sha256": resources,
        }

    def write_manifest(self, path):
        Path(path).write_text(json.dumps(self.manifest(), indent=2), encoding="utf-8")
