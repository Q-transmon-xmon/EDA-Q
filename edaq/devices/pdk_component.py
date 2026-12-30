"""Native EDA-Q component wrapper preserving raw PDK layers and explicit ports."""

import math

import klayout.db as kdb

from edaq.core.component import Component
from edaq.core.parameters import Param
from edaq.pdk.qfoundry import to_shapely


class PDKComponent(Component):
    element = Param("String", "Source-backed PDK catalog identifier", default="")
    native_parameters = Param(
        "Dict", "Parameters in upstream PCell units (usually micrometres)", default={}
    )
    layer_bindings = Param(
        "Dict", "Physical layer/datatype to semantic/subtract mapping", default={}
    )
    terminal_bindings = Param(
        "Dict", "Explicit native pin role and interface annotations", default={}
    )

    def make(self):
        if self.design.pdk is None or not hasattr(self.design.pdk, "catalog"):
            raise ValueError("PDKComponent needs a provider with a native component catalog")
        artifact = self.design.pdk.catalog.create(self.element, **self.native_parameters)
        available = {f"{layer}/{datatype}" for layer, datatype in artifact.layers()}
        if set(self.layer_bindings) - available:
            raise ValueError("Layer binding refers to a layer absent from the native cell")
        pins = artifact.ports()
        if set(self.terminal_bindings) - {pin["name"] for pin in pins}:
            raise ValueError("Terminal binding refers to an absent native pin")
        if len({pin["name"] for pin in pins}) != len(pins):
            raise ValueError("Native pin names must be unique before terminal binding")
        for binding in self.layer_bindings.values():
            if set(binding) - {"semantic", "subtract", "helper"}:
                raise ValueError("Unknown layer binding annotation")
        for binding in self.terminal_bindings.values():
            if set(binding) - {
                "role",
                "interface",
                "capabilities",
                "unused",
                "node",
                "gap",
                "max_connections",
            }:
                raise ValueError("Unknown terminal binding annotation")
        transform = kdb.ICplxTrans(
            1, self.rotation, False, round(self.pos_x / 1e-9), round(self.pos_y / 1e-9)
        )
        self.native_artifact = artifact
        self.metadata = {
            "pdk_element": self.element,
            "source": artifact.source,
            "adaptations": artifact.adaptations,
            "native_layers": artifact.layers(),
        }
        deck_masks = {
            (mask.layer, mask.datatype): (name, mask.polarity)
            for name, mask in self.design.pdk.technology.layers.items()
        }
        for layer, datatype in artifact.layers():
            region = kdb.Region(
                artifact.cell.begin_shapes_rec(artifact.layout.layer(layer, datatype))
            ).merged()
            if region.is_empty():
                continue
            binding = self.layer_bindings.get(f"{layer}/{datatype}", {})
            default_name, polarity = deck_masks.get(
                (layer, datatype), (f"pdk_{layer}_{datatype}", "positive")
            )
            semantic = binding.get("semantic", default_name)
            self.add_geometry(
                to_shapely(region.transformed(transform)),
                semantic,
                subtract=binding.get(
                    "subtract", polarity == "negative" and semantic == default_name
                ),
                helper=binding.get("helper", False),
            )
        for index, pin in enumerate(pins):
            x, y = pin["position"]
            a = math.radians(self.rotation)
            position = (
                self.pos_x + x * math.cos(a) - y * math.sin(a),
                self.pos_y + x * math.sin(a) + y * math.cos(a),
            )
            binding = self.terminal_bindings.get(pin["name"], {})
            self.add_terminal(
                pin["name"] or f"pin_{index}",
                position,
                (pin["direction"] + self.rotation) % 360,
                width=pin["width"],
                role=binding.get("role"),
                interface=binding.get("interface", "native_pin"),
                capabilities=tuple(binding.get("capabilities", ())),
                unused=binding.get("unused", "external"),
                node=binding.get("node"),
                gap=binding.get("gap"),
                max_connections=binding.get("max_connections", 1),
            )

    def get_contact_points(self):
        return {name: terminal.position for name, terminal in self.terminals.items()}


def native_component_library(provider, library=None):
    """All shipped native elements; physical routing compatibility requires bindings."""
    from .library import ComponentLibrary, ComponentModel

    library = library or ComponentLibrary()
    for identifier, element in provider.catalog.elements.items():
        if element.kind != "external":
            library.register_device(
                identifier, ComponentModel(PDKComponent, identifier, {"element": identifier})
            )
    return library
