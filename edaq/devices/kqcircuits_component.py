"""KQC native snapshots in the v4 component and calculation contracts."""

import copy

from edaq.core.component import Component
from edaq.core.parameters import Param
from edaq.devices.library import ComponentLibrary, ComponentModel


class KQComponent(Component):
    """Immutable native PCell snapshot with explicit face/layer semantics."""

    element = Param("String", "Native KQC identifier", default="")
    native_options = Param("Dict", "Upstream micrometre parameters", default={})
    terminal_bindings = Param("Dict", "Native port role annotations", default={})
    face_mapping = Param("Dict", "Native face to registered EDA-Q chip", default={})

    def __init__(self, *args, artifact=None, **kwargs):
        self.native_artifact = artifact
        self._imported = artifact is not None
        self._snapshot = None
        super().__init__(*args, **kwargs)

    def make(self):
        from edaq.pdk.kqcircuits import KQCatalog

        if not isinstance(getattr(self.design.pdk, "catalog", None), KQCatalog):
            raise ValueError("KQComponent requires KQProvider")
        self.design.pdk.technology.require_model(self.element)
        if not self._imported:
            if set(self.native_options) & {"pos_x", "pos_y", "orientation", "chip"}:
                raise ValueError("Native pose belongs to v4 placement")
            self.native_artifact = self.design.pdk.catalog.create(
                self.element,
                **self.native_options,
                pos_x=f"{self.pos_x}m",
                pos_y=f"{self.pos_y}m",
                orientation=self.rotation,
            )
        native = self.native_artifact
        if (
            native.identifier != self.element
            or native.session.catalog.root != self.design.pdk.catalog.root
        ):
            raise ValueError("Native artifact differs from selected model/source")
        if self._snapshot is None or not self._imported:
            self._snapshot = copy.deepcopy((native.ports(), native.geometry(), native.metadata()))
        pins, rows, metadata = self._snapshot
        if set(self.terminal_bindings) - {p["name"] for p in pins}:
            raise ValueError("Binding refers to absent KQC port")
        faces = {r["chip"] for r in [*rows, *pins] if r["chip"] != "auxiliary"}
        mapping = self.face_mapping or ({f: self.chip for f in faces} if len(faces) <= 1 else {})
        if mapping.keys() != faces or set(mapping.values()) - self.design.chips.keys():
            raise ValueError(
                "Multiface PCell needs a face_mapping for every face to a registered chip"
            )
        for row in rows:
            semantic = row["layer"]
            if (
                row["raw"]
                and not row["helper"]
                and semantic not in self.design.pdk.technology.layers
            ):
                raise ValueError(f"Native layer {semantic} missing from process deck")
            # Derived conductors are analysis helpers; native masks remain intact.
            self.add_geometry(
                row["geometry"],
                semantic,
                subtract=row["subtract"],
                helper=row["helper"] or not row["raw"],
                chip=mapping.get(row["chip"], self.chip),
            )
        for pin in pins:
            binding = self.terminal_bindings.get(pin["name"], {})
            if set(binding) - {"role", "capabilities", "node", "unused", "max_connections"}:
                raise ValueError("Port bindings cannot change native interface semantics")
            self.add_terminal(
                pin["name"],
                pin["position"],
                pin["direction"],
                width=pin["width"],
                gap=pin["gap"],
                interface=pin["interface"],
                chip=mapping[pin["chip"]],
                role=binding.get("role"),
                capabilities=tuple(binding.get("capabilities", ())),
                node=binding.get("node"),
                unused=binding.get("unused", "external"),
                max_connections=binding.get("max_connections", 1),
            )
        self.metadata = copy.deepcopy(metadata)
        self.metadata["v4_face_mapping"] = dict(mapping)
        self.analysis_model = {
            "native": copy.deepcopy(metadata),
            "resolved_review_rows": [
                {"name": r["name"], "wkb": r["geometry"].wkb_hex} for r in rows if not r["raw"]
            ],
        }

    def update_options(self, **new_options):
        """Rebuild standalone devices; imported assembly snapshots are immutable."""
        if self._imported:
            raise ValueError("Imported KQC snapshot is immutable; rebuild native assembly")
        super().update_options(**new_options)

    def get_contact_points(self):
        """Return native terminal positions in SI coordinates."""
        return {name: t.position for name, t in self.terminals.items()}


def import_kqc_component(
    design,
    native,
    *,
    name=None,
    chip="main",
    terminal_bindings=None,
    layer_bindings=None,
    face_mapping=None,
):
    """Import native masks and ports using the declared face-to-die mapping."""
    parsed = native.parse_options()
    return design.add_component(
        KQComponent,
        name or native.name,
        artifact=native,
        element=native.identifier,
        chip=chip,
        pos_x=parsed.pos_x * 1e-6,
        pos_y=parsed.pos_y * 1e-6,
        rotation=parsed.orientation,
        terminal_bindings=terminal_bindings or {},
        face_mapping=face_mapping or {},
    )


def kqc_component_library(provider, library=None):
    """Register every catalog PCell in the common v4 component library."""
    library = library or ComponentLibrary()
    for identifier in provider.catalog.elements:
        library.register_device(
            identifier, ComponentModel(KQComponent, identifier, {"element": identifier})
        )
    return library
