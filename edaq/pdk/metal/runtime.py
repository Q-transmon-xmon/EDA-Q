"""Real upstream Metal execution, SI geometry/pins and preserved junction models."""

import copy
import math
from dataclasses import dataclass
from typing import Any

import gdstk
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

from ._dependency import require_quantum_metal
from .catalog import plain


def validate_options(options, template, path="options"):
    for key, value in options.items():
        if key not in template:
            raise ValueError(f"Unknown Metal option {path}.{key}")
        if key == "connection_pads":
            for name, pad in value.items():
                validate_options(
                    pad, template.get("_default_connection_pads", {}), f"{path}.{key}.{name}"
                )
        elif isinstance(value, dict) and isinstance(template[key], dict) and template[key]:
            validate_options(value, template[key], f"{path}.{key}")


class MetalSession:
    """One actual QDesign for endpoint-aware QRoute components and shared variables."""

    def __init__(self, catalog, *, variables=None):
        require_quantum_metal()
        from qiskit_metal import designs
        from qiskit_metal.renderers.renderer_gds.gds_renderer import QGDSRenderer

        self.catalog = catalog
        self.design = designs.DesignPlanar(enable_renderers=False)
        self.design.variables.update(copy.deepcopy(variables or {}))
        self.renderer = QGDSRenderer(self.design, initiate=False)
        # Capture the actual design-unit conversion rather than assuming mm.
        import pint

        self.scale = float(
            pint.UnitRegistry().Quantity(1, self.design.get_units()).to("m").magnitude
        )

    def create(self, identifier, *, name=None, options=None):
        """Build atomically: failed native builds leave no geometry or pins behind."""
        cls = self.catalog.component_class(identifier)
        options = copy.deepcopy(options or {})
        validate_options(options, cls.get_template_options(self.design))
        if name is not None and name in self.design.components:
            raise ValueError(f"Duplicate Metal component name: {name}")
        existing = set(self.design.components)
        try:
            component = cls(self.design, name=name, options=options)
            if component.status != "good":
                raise ValueError(f"Metal build failed: {identifier}: {component.status}")
        except Exception:
            for created in set(self.design.components) - existing:
                self.design.delete_component(created)
            raise
        return MetalCell(identifier, self, component)


@dataclass
class MetalCell:
    identifier: str
    session: MetalSession
    component: Any

    @property
    def source(self):
        return self.session.catalog.require(self.identifier).source

    def ports(self):
        scale = self.session.scale
        return [
            {
                "name": name,
                "position": tuple(float(v) * scale for v in pin["middle"]),
                "direction": math.degrees(math.atan2(pin["normal"][1], pin["normal"][0])) % 360,
                "width": float(pin["width"]) * scale,
                "gap": float(pin["gap"]) * scale,
                "normal": plain(pin["normal"]),
                "chip": str(pin["chip"]),
                "net_id": int(pin["net_id"]),
                "interface": "electrical",
            }
            for name, pin in self.component.pins.items()
        ]

    def geometry(self):
        from qiskit_metal.toolbox_metal.parsing import is_true

        records = []
        for table, frame in self.session.design.qgeometry.tables.items():
            for _, row in frame[frame.component == self.component.id].iterrows():
                geometry = row.geometry
                simulation = table == "junction"
                if table == "path":
                    # Use the actual upstream renderer primitive including native
                    # fillet, joins, cap and path width behavior, in design units.
                    primitive = self.session.renderer._qgeometry_to_gds(row)
                    if primitive is None:
                        raise ValueError(f"Unsupported Metal path {row['name']}")
                    polygons = (
                        primitive.to_polygons()
                        if isinstance(primitive, (gdstk.FlexPath, gdstk.RobustPath))
                        else [primitive]
                    )
                    geometry = unary_union([Polygon(p.points) for p in polygons])
                elif simulation:
                    geometry = geometry.buffer(float(row.width) / 2, cap_style=2)
                elif table != "poly":
                    raise ValueError(f"Unsupported Metal qgeometry table {table!r}")
                geometry = affinity.scale(
                    geometry, self.session.scale, self.session.scale, origin=(0, 0)
                )
                records.append(
                    {
                        "name": str(row["name"]),
                        "table": table,
                        "layer": int(row.layer),
                        "chip": str(row["chip"]),
                        "subtract": is_true(row["subtract"]),
                        "helper": is_true(row["helper"]) or simulation,
                        "simulation_junction": simulation,
                        "geometry": geometry,
                        "source_wkb": row.geometry.wkb_hex,
                        "width_native": plain(row.get("width")),
                        "fillet_native": plain(row.get("fillet")),
                    }
                )
        if not records:
            # OpenToGround and ShortToGround legitimately define only pins.
            if not self.component.pins:
                raise ValueError(f"{self.identifier}: neither geometry nor pins generated")
        return records

    def metadata(self):
        return {
            "identifier": self.identifier,
            "source": self.source,
            "options_native": plain(self.component.options),
            "parsed_options_native": plain(self.component.parse_options()),
            "variables_native": plain(self.session.design.variables),
            "native_unit": self.session.design.get_units(),
            "scale_to_m": self.session.scale,
            "junction_policy": "simulation_only_no_fabrication_mask",
            "functional_adapter": plain(getattr(self.component, "_edaq_adapter", None)),
        }

    def write(self, path):
        """Raw review layers: datatype 0 metal, 1 cutout, 2 helper, 3 model JJ.

        This preserves qgeometry semantics, not a resolved fabrication mask.
        """
        from .export import write_review_geometry

        return write_review_geometry(self.geometry(), path)
