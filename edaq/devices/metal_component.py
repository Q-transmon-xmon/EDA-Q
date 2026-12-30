"""Native Metal QComponent adapter; preserves connector pins as electrical ends."""

import copy

from edaq.core.component import Component
from edaq.core.parameters import Param
from edaq.devices.library import ComponentLibrary, ComponentModel
from edaq.pdk.metal.catalog import plain


class MetalComponent(Component):
    element = Param("String", "Metal catalog identifier", default="")
    native_options = Param("Dict", "Upstream options in native design units", default={})
    terminal_bindings = Param("Dict", "Explicit native pin role annotations", default={})
    face_mapping = Param("Dict", "Native chip to registered EDA-Q chip", default={})
    layer_bindings = Param(
        "Dict", "Native physical layer to v4 semantic layer", default={"1": "base_metal"}
    )

    def __init__(self, *args, artifact=None, **kwargs):
        self.native_artifact = artifact
        self._imported = artifact is not None
        self._snapshot = None
        super().__init__(*args, **kwargs)

    def make(self):
        from edaq.pdk.metal.catalog import MetalCatalog

        if not isinstance(getattr(self.design.pdk, "catalog", None), MetalCatalog):
            raise ValueError("MetalComponent requires a Metal catalog provider")
        self.design.pdk.technology.require_model(self.element)
        if not self._imported:
            from edaq.pdk.metal.runtime import MetalSession

            if set(self.native_options) & {"pos_x", "pos_y", "orientation", "chip"}:
                raise ValueError("Metal pose belongs to v4 placement, not native_options")
            if self.element == "metal.tlines.PolylineCPW" and any(
                (self.pos_x, self.pos_y, self.rotation)
            ):
                raise ValueError("PolylineCPW uses absolute points; v4 pose must be zero")
            session = MetalSession(self.design.pdk.catalog, variables=self.design.variables)
            self.native_artifact = session.create(
                self.element,
                options={
                    **self.native_options,
                    "pos_x": f"{self.pos_x}m",
                    "pos_y": f"{self.pos_y}m",
                    "orientation": self.rotation,
                },
            )
        native = self.native_artifact
        if (
            native.identifier != self.element
            or native.session.catalog.root != self.design.pdk.catalog.root
        ):
            raise ValueError("Native Metal artifact differs from the selected model/source")
        if self._snapshot is None or not self._imported:
            self._snapshot = copy.deepcopy((native.ports(), native.geometry(), native.metadata()))
        pins, geometry, metadata = self._snapshot
        native_chips = {p["chip"] for p in pins} | {r["chip"] for r in geometry}
        mapping = self.face_mapping or (
            {c: self.chip for c in native_chips} if len(native_chips) <= 1 else {}
        )
        if mapping.keys() != native_chips or set(mapping.values()) - self.design.chips.keys():
            raise ValueError("Multi-chip Metal component needs a face_mapping to registered chips")
        if set(self.terminal_bindings) - {p["name"] for p in pins}:
            raise ValueError("Binding refers to an absent Metal pin")
        for row in geometry:
            semantic = (
                "junction_model"
                if row["simulation_junction"]
                else self.layer_bindings.get(str(row["layer"]))
            )
            if semantic is None:
                raise ValueError(f"Unmapped Metal layer {row['layer']}; supply layer_bindings")
            if not row["helper"] and semantic not in self.design.pdk.technology.layers:
                raise ValueError(
                    f"Metal layer binding {semantic!r} is absent from the process deck"
                )
            self.add_geometry(
                row["geometry"],
                semantic,
                subtract=row["subtract"],
                helper=row["helper"],
                chip=mapping[row["chip"]],
            )
        for pin in pins:
            binding = self.terminal_bindings.get(pin["name"], {})
            if set(binding) - {"role", "capabilities", "node", "unused", "max_connections"}:
                raise ValueError(
                    "Metal native pins stay electrical; unknown or incompatible binding"
                )
            self.add_terminal(
                pin["name"],
                pin["position"],
                pin["direction"],
                width=pin["width"],
                gap=pin["gap"],
                interface="electrical",
                chip=mapping[pin["chip"]],
                role=binding.get("role"),
                capabilities=tuple(binding.get("capabilities", ())),
                node=binding.get("node"),
                unused=binding.get("unused", "external"),
                max_connections=binding.get("max_connections", 1),
            )
        self.metadata = copy.deepcopy(metadata)
        self.metadata["v4_chip_mapping"] = dict(mapping)
        self.metadata["import_policy"] = (
            "immutable_snapshot" if self._imported else "rebuild_native"
        )
        self.analysis_model = {
            "native": copy.deepcopy(metadata),
            "junction_models": [
                {k: v for k, v in r.items() if k != "geometry"}
                for r in geometry
                if r["simulation_junction"]
            ],
            "zero_area_rows": [
                {"name": r["name"], "source_wkb": r["source_wkb"]}
                for r in geometry
                if r["geometry"].area == 0
            ],
        }

    def update_options(self, **new_options):
        if self._imported:
            raise ValueError(
                "Imported Metal components are immutable snapshots; rebuild the native assembly and reimport"
            )
        super().update_options(**new_options)

    def get_contact_points(self):
        return {name: t.position for name, t in self.terminals.items()}


def metal_component_library(provider, library=None):
    library = library or ComponentLibrary()
    for identifier in provider.catalog.elements:
        library.register_device(
            identifier, ComponentModel(MetalComponent, identifier, {"element": identifier})
        )
    return library


def import_metal_component(
    design,
    native,
    *,
    name=None,
    chip="main",
    terminal_bindings=None,
    layer_bindings=None,
    face_mapping=None,
):
    design.pdk.technology.require_model(native.identifier)
    parsed = native.component.parse_options()
    return design.add_component(
        MetalComponent,
        name or native.component.name,
        artifact=native,
        element=native.identifier,
        pos_x=float(parsed.get("pos_x", 0)) * native.session.scale,
        pos_y=float(parsed.get("pos_y", 0)) * native.session.scale,
        rotation=float(parsed.get("orientation", 0)),
        chip=chip,
        native_options={
            k: plain(v)
            for k, v in native.component.options.items()
            if k not in {"pos_x", "pos_y", "orientation", "chip"}
        },
        terminal_bindings=terminal_bindings or {},
        face_mapping=face_mapping or {},
        layer_bindings=layer_bindings or {"1": "base_metal"},
    )
