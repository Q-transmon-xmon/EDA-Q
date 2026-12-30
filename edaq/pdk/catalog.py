"""Complete source-backed PDK catalog, including native cells and process resources."""

import ast
import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class PDKElement:
    identifier: str
    category: str
    kind: str
    source: str
    module: str = ""
    class_name: str = ""
    experimental: bool = False


class QFoundryCatalog:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.elements = {}
        package = self.root / "qfoundry/tech/pymacros/qfoundry"
        for category in ("chips", "elements", "junctions", "qubits", "__development__"):
            for path in sorted((package / category).rglob("*.py")):
                if path.name.startswith("__"):
                    continue
                for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
                    bases = (
                        [ast.unparse(base) for base in node.bases]
                        if isinstance(node, ast.ClassDef)
                        else []
                    )
                    if isinstance(node, ast.ClassDef) and any(
                        b in {"Chip", "Marker", "Element"} or b.endswith("PCellDeclarationHelper")
                        for b in bases
                    ):
                        relative = path.relative_to(package).with_suffix("")
                        identifier = "qfoundry." + ".".join((*relative.parts[:-1], node.name))
                        self.elements[identifier] = PDKElement(
                            identifier,
                            category,
                            "pcell",
                            str(path),
                            "qfoundry." + ".".join(relative.parts),
                            node.name,
                            category == "__development__",
                        )
        for category, folder, extensions in (
            ("fixed_cells", "fixed_cells", {".oas", ".gds"}),
            ("static_cells", "gds", {".oas", ".gds"}),
        ):
            for path in sorted((self.root / "qfoundry/tech" / folder).glob("*")):
                if path.suffix in extensions:
                    import klayout.db as kdb

                    layout = kdb.Layout()
                    layout.read(str(path))
                    tops = list(layout.top_cells())
                    for top in tops:
                        suffix = f".{top.name}" if len(tops) > 1 else ""
                        identifier = f"qfoundry.{category}.{path.stem}{suffix}"
                        self.elements[identifier] = PDKElement(
                            identifier, category, "fixed", str(path), class_name=top.name
                        )
        # These are registered by upstream library.py but supplied by a separate package.
        for name in ("Waveguide", "Pin"):
            identifier = f"qfoundry.external.{name}"
            self.elements[identifier] = PDKElement(
                identifier, "external", "external", "kcq", f"kcq.pcells.{name}", name
            )

    def require(self, identifier):
        try:
            return self.elements[identifier]
        except KeyError as exc:
            raise ValueError(f"Unknown PDK element {identifier!r}") from exc

    def manifest(self):
        resources = {}
        for path in sorted((self.root / "qfoundry/tech").rglob("*")):
            if path.is_file() and path.suffix.lower() in {
                ".py",
                ".xml",
                ".lyt",
                ".lyp",
                ".lydrc",
                ".xs",
                ".oas",
                ".gds",
                ".json",
                ".lym",
            }:
                resources[str(path.relative_to(self.root))] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
        return {
            "schema_version": 1,
            "root": str(self.root),
            "elements": [asdict(e) for e in self.elements.values()],
            "resources_sha256": resources,
        }

    def parameters(self, identifier):
        element = self.require(identifier)
        if element.kind == "fixed":
            return {}
        from .native import declaration

        obj = declaration(self.root, element)
        return {
            p.name: {"default": str(p.default), "type": p.type, "description": p.description}
            for p in obj.get_parameters()
        }

    def create(self, identifier, **parameters):
        from .native import create_native

        return create_native(self, self.require(identifier), parameters)

    def write_manifest(self, path):
        Path(path).write_text(json.dumps(self.manifest(), indent=2), encoding="utf-8")
