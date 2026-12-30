"""Native QFoundry PCell bridge. Keeps upstream geometry and layer identities.

The optional kcq pin dependency has a documented headless adapter. Its metadata
is deliberately marked as native_pin rather than being guessed as drive/flux.
No kcq module is impersonated and no upstream source is changed on disk.
"""

import ast
import hashlib
import importlib
import importlib.util
import json
import math
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import klayout.db as kdb

from .qfoundry import DBU, _modules

_libraries: dict[str, Any] = {}
_adaptations: dict[str, str] = {}
_production_errors: list[str] = []


class NativeCellError(RuntimeError):
    pass


class _HeadlessPins:
    @staticmethod
    def add_pin(cell, layout, name, position, angle_deg, width, layer):
        # Upstream convention: physical layer N, reserved pin datatype 4.
        target = layout.layer(int(layer), 4)
        angle = math.radians(angle_deg)
        half = max(width, 1.0) / 2
        path = kdb.DPath(
            [
                kdb.DPoint(
                    position.x - half * math.cos(angle), position.y - half * math.sin(angle)
                ),
                kdb.DPoint(
                    position.x + half * math.cos(angle), position.y + half * math.sin(angle)
                ),
            ],
            max(width, 0.001),
        )
        cell.shapes(target).insert(path)
        cell.shapes(target).insert(kdb.DText(name, kdb.DTrans(position)))
        values = json.loads(cell.property("edaq.native_pins") or "[]")
        values.append(
            {
                "name": name,
                "x": position.x,
                "y": position.y,
                "angle_deg": angle_deg,
                "width": width,
                "layer": int(layer),
            }
        )
        cell.set_property("edaq.native_pins", json.dumps(values))


pins = _HeadlessPins()


def _load_module(root, element):
    _modules(str(root))  # Enforces single selected upstream PDK root per process.
    if element.module in sys.modules:
        return sys.modules[element.module]
    path = Path(element.source)
    source = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(source)
    adapted = False
    if importlib.util.find_spec("kcq") is None:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "kcq.geometry":
                node.module = "edaq.pdk.native"
                adapted = True
    spec = importlib.util.spec_from_file_location(element.module, path)
    if spec is None:
        raise NativeCellError(f"Cannot load native source module {element.module!r}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[element.module] = module
    try:
        exec(compile(tree, str(path), "exec"), module.__dict__)
    except Exception:
        sys.modules.pop(element.module, None)
        raise
    if adapted:
        _adaptations[element.module] = "headless pin metadata adapter; kcq unavailable"
    return module


def declaration(root, element):
    if element.kind == "external":
        try:
            return getattr(importlib.import_module(element.module), element.class_name)()
        except ImportError as exc:
            raise NativeCellError(f"{element.identifier}: requires upstream kcq package") from exc
    module = _load_module(root, element)
    upstream = getattr(module, element.class_name)
    # A removed KQCircuits option used by the upstream frame. Preserve its false default.
    attributes: dict[str, Any] = {}
    if element.class_name == "FrameQF10" and not hasattr(upstream, "with_face1_gnd_tsvs"):
        attributes["with_face1_gnd_tsvs"] = False
        _adaptations[element.module] = "KQCircuits legacy with_face1_gnd_tsvs default=False"

    def produce_impl(self):
        try:
            upstream.produce_impl(self)
        except Exception as exc:
            _production_errors.append(f"{element.identifier}: {exc}")
            raise

    attributes["produce_impl"] = produce_impl
    adapted = type(element.class_name, (upstream,), attributes)
    return adapted()


@dataclass
class NativePDKCell:
    identifier: str
    layout: Any
    cell: Any
    parameters: dict[str, Any]
    source: str
    adaptations: dict[str, str] = field(default_factory=dict)
    sidecar_pins: list[dict[str, Any]] = field(default_factory=list)

    def layers(self):
        return [
            (p.layer, p.datatype)
            for p in self.layout.layer_infos()
            if not self.cell.bbox(self.layout.layer(p)).empty()
        ]

    def write(self, path):
        from edaq.core.polygon_export import fracture_positive

        # Resolve native holes explicitly: GDS implicit slits can cut angled edges
        # off-grid. Keep text, but export physical polygons in a flat target cell.
        target = kdb.Layout()
        target.dbu = self.layout.dbu
        top = target.create_cell(self.cell.name)
        for layer, datatype in self.layers():
            index = self.layout.layer(layer, datatype)
            shapes = top.shapes(target.layer(layer, datatype))
            # Form polygons before hierarchy transforms. Transforming native paths
            # first can round their widths differently from the source region.
            region = kdb.Region(self.cell.begin_shapes_rec(index)).merged()
            iterator = self.cell.begin_shapes_rec(index)
            while not iterator.at_end():
                if iterator.shape().is_text():
                    shapes.insert(iterator.shape().text.transformed(iterator.trans()))
                iterator.next()
            shapes.insert(fracture_positive(region))
        options = kdb.SaveLayoutOptions()
        options.set_format_from_filename(str(path))
        options.select_cell(top.cell_index())
        target.write(str(path), options)

    def ports(self):
        values = []

        def collect(cell, trans):
            for pin in json.loads(cell.property("edaq.native_pins") or "[]"):
                point = trans * kdb.Point(round(pin["x"] / DBU), round(pin["y"] / DBU))
                values.append(
                    {
                        "name": pin["name"],
                        "position": (point.x * 1e-9, point.y * 1e-9),
                        "direction": (
                            trans.angle
                            + (-pin["angle_deg"] if trans.is_mirror() else pin["angle_deg"])
                        )
                        % 360,
                        "width": pin["width"] * trans.mag * 1e-6,
                        "layer": pin["layer"],
                        "interface": "native_pin",
                    }
                )
            for inst in cell.each_inst():
                for transform in inst.cell_inst.each_cplx_trans():
                    collect(inst.cell, trans * transform)

        collect(self.cell, kdb.ICplxTrans())
        values.extend(
            {
                "name": p["name"],
                "position": (p["x"] * 1e-6, p["y"] * 1e-6),
                "direction": p["angle_deg"],
                "width": p["width"] * 1e-6,
                "layer": p["layer"],
                "interface": "native_pin",
            }
            for p in self.sidecar_pins
        )
        return values


def create_native(catalog, element, parameters):
    if element.kind == "fixed":
        if parameters:
            raise ValueError("Fixed PDK cells do not accept parameters")
        layout = kdb.Layout()
        layout.read(element.source)
        if abs(layout.dbu - DBU) > 1e-12:
            raise NativeCellError("Native adapter requires the 1 nm backend grid")
        sidecar = Path(element.source).with_suffix(".json")
        return NativePDKCell(
            element.identifier,
            layout,
            layout.cell(element.class_name),
            {},
            element.source,
            sidecar_pins=(
                json.loads(sidecar.read_text()).get("pins", []) if sidecar.exists() else []
            ),
        )
    key = str(catalog.root)
    from edaq.pdk.kqcircuits.catalog import _load_kqcircuits

    _load_kqcircuits()
    from kqcircuits.util import label_polygons

    if not Path(label_polygons.OAS_PATH).exists():
        font = Path(os.environ.get("EDAQ_KQCIRCUITS_FONT", ""))
        if not font.is_file():
            font = (
                catalog.root.parent
                / "KQCircuits/klayout_package/python/kqcircuits/util/font_polygons.oas"
            )
        if not font.exists():
            font = (
                Path(__file__).resolve().parents[3]
                / "KQCircuits/klayout_package/python/kqcircuits/util/font_polygons.oas"
            )
        if not font.exists() and element.category == "chips":
            raise NativeCellError("KQCircuits font_polygons.oas resource is missing")
        if font.exists():
            label_polygons.OAS_PATH = str(font)
            _adaptations["kqcircuits.font"] = (
                f"{font}; sha256={hashlib.sha256(font.read_bytes()).hexdigest()}"
            )
    if key not in _libraries:
        library = kdb.Library()
        library.description = "EDA-Q native QFoundry catalog bridge"
        library.technology = "qfoundry"
        library.layout().dbu = DBU
        # Register dependencies first, not the full upstream GUI/autoload script.
        for identifier in (
            "qfoundry.junctions.Manhattan",
            "qfoundry.elements.BenasqueBridge",
            "qfoundry.elements.Port",
        ):
            dep = catalog.require(identifier)
            library.layout().register_pcell(dep.class_name, declaration(catalog.root, dep))
        library.register("qfoundry")
        _libraries[key] = library
    library = _libraries[key]
    obj = declaration(catalog.root, element)
    known = {p.name for p in obj.get_parameters()}
    unknown = set(parameters) - known
    if unknown:
        raise ValueError(f"Unknown native PDK parameters: {sorted(unknown)}")
    library.layout().register_pcell(element.class_name, obj)
    _production_errors.clear()
    cell = library.layout().create_cell(element.class_name, parameters)
    if _production_errors:
        raise NativeCellError("; ".join(_production_errors))
    if cell is None or cell.dbbox().empty():
        raise NativeCellError(f"{element.identifier}: native PCell generated no geometry")
    # KLayout can swallow Python production exceptions and leave an error marker.
    error_layer = library.layout().find_layer(kdb.LayerInfo(1000, 0))
    if error_layer is not None and not cell.bbox(error_layer).empty():
        raise NativeCellError(f"{element.identifier}: upstream production left error markers")
    return NativePDKCell(
        element.identifier,
        library.layout(),
        cell,
        dict(parameters),
        element.source,
        dict(_adaptations),
    )
