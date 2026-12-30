"""Native KLayout PCell execution with SI boundary and intact raw layer identity."""

import copy
import math
from dataclasses import dataclass
from typing import Any

import klayout.db as kdb
from addict import Dict

from edaq.pdk.qfoundry import to_shapely

from .catalog import _plain


class KQSession:
    """Shared native layout, strict options, transactional instances and placement."""

    def __init__(self, catalog, *, variables=None):
        self.catalog = catalog
        self.layout = kdb.Layout()
        self.layout.dbu = 0.001
        self.scale = 1e-6
        self.design = self
        self.variables = copy.deepcopy(variables or {})
        self.cells, self.connections = {}, set()

    def create(self, identifier, *, name=None, options=None):
        """Create actual upstream PCell; placement is SI strings or native um numbers."""
        cls = self.catalog.component_class(identifier)
        cls()
        options = copy.deepcopy(options or {})
        name = name or f"cell_{len(self.cells)}"
        if name in self.cells:
            raise ValueError(f"Duplicate KQCircuits component name: {name}")
        pose = {
            k: options.pop(k, default)
            for k, default in (("pos_x", 0), ("pos_y", 0), ("orientation", 0))
        }
        options.pop("chip", None)
        unknown = options.keys() - cls.get_schema().keys()
        if unknown:
            raise ValueError(f"Unknown KQCircuits options: {sorted(unknown)}")
        from kqcircuits.util.error_on_cell import find_cells_with_error

        native = cls.create(self.layout, **options)
        errors = find_cells_with_error(self.layout, native.cell_index())
        if errors:
            raise ValueError("; ".join(e[1] for e in errors))
        parsed = {}
        for key, value in pose.items():
            if key == "orientation":
                parsed[key] = float(value)
            elif isinstance(value, str):
                import pint

                parsed[key] = float(pint.UnitRegistry().Quantity(value).to("um").magnitude)
            else:
                parsed[key] = float(value)
        transform = kdb.DCplxTrans(
            1, parsed["orientation"], False, parsed["pos_x"], parsed["pos_y"]
        )
        cell = self.layout.create_cell("__edaq_" + name)
        cell.insert(kdb.DCellInstArray(native.cell_index(), transform))
        artifact = KQCell(identifier, self, native, cell, name, parsed, options)
        # Detect empty/base classes and runtime errors before committing a name.
        if not artifact.geometry() and not artifact.ports() and not artifact.reference_points():
            self.layout.delete_cell(cell.cell_index())
            raise ValueError(
                f"{identifier}: native cell has no geometry, ports or reference points"
            )
        self.cells[name] = artifact
        return artifact

    def _delete(self, name):
        cell = self.cells.pop(name, None)
        if cell:
            self.layout.delete_cell(cell.cell.cell_index())
        self.connections = {p for p in self.connections if p[0] != name}

    def _connect(self, left, right):
        if left in self.connections or right in self.connections:
            raise ValueError("Native endpoint already connected")
        self.connections.update((left, right))


@dataclass
class KQCell:
    identifier: str
    session: KQSession
    native: Any
    cell: Any
    name: str
    pose: dict
    options: dict

    @property
    def component(self):
        """Placement facade; actual upstream PCell is available as native."""
        return self

    def parse_options(self):
        """Parsed native PCell parameters and wrapper placement (micrometres)."""
        return Dict({**self.native.pcell_parameters_by_name(), **self.pose})

    def reference_points(self):
        """All native reference markers transformed into SI assembly coordinates."""
        from kqcircuits.defaults import default_layers
        from kqcircuits.elements.element import get_refpoints

        return {
            name: (point.x * 1e-6, point.y * 1e-6)
            for name, point in get_refpoints(
                self.session.layout.layer(default_layers["refpoints"]), self.cell
            ).items()
        }

    def ports(self):
        """Native named ports; electrical normals require explicit corner refpoints."""
        from kqcircuits.defaults import default_faces
        from kqcircuits.elements.element import get_refpoints

        refs = self.reference_points()
        parsed = self.parse_options()
        records = []
        for face, layers in default_faces.items():
            if "ports" not in layers:
                continue
            ports = get_refpoints(
                self.session.layout.layer(layers["ports"]), self.cell, rec_levels=1
            )
            for name, point in ports.items():
                native_name = name or "port"
                ref = name if "port" in name else "port_" + name if name else "port"
                xy = (point.x * 1e-6, point.y * 1e-6)
                corner = refs.get(ref + "_corner")
                direction = (
                    math.degrees(math.atan2(corner[1] - xy[1], corner[0] - xy[0])) % 360
                    if corner
                    else 0
                )
                width, gap = float(parsed.get("a", 10)) * 1e-6, float(parsed.get("b", 6)) * 1e-6
                # Swissmon explicitly uses per-coupler cross-sections.
                if self.identifier.endswith(".Swissmon") and name.startswith("cplr"):
                    index = int(name[-1])
                    width = float(parsed.port_width[index]) * 1e-6
                    gap = float(parsed.cpl_b[index]) * 1e-6
                normalized_name = (
                    {"a": "start", "b": "end"}.get(native_name, native_name)
                    if self.identifier == "kqc.elements.WaveguideCoplanar"
                    else native_name
                )
                records.append(
                    {
                        "name": normalized_name,
                        "native_name": native_name,
                        "position": xy,
                        "direction": direction,
                        "width": width,
                        "gap": gap,
                        "chip": face,
                        "interface": "electrical" if corner else "field",
                        "native_refpoint": ref,
                        "direction_declared": corner is not None,
                    }
                )
        return records

    def geometry(self):
        """Preserve every raw face layer and expose finite base-metal conductors.

        KQC gap masks remain raw gap masks. Derived conductor rows are for
        connection review only, never an extra fabrication layer. Port caps
        bound open CPW electrodes when resolving a negative-tone cell.
        """
        from kqcircuits.defaults import default_faces

        layout = self.session.layout
        lookup = {
            (v.layer, v.datatype): (face, key)
            for face, layers in default_faces.items()
            for key, v in layers.items()
            if hasattr(v, "layer")
        }
        result, regions = [], {}
        for index in layout.layer_indices():
            info = layout.get_info(index)
            region = kdb.Region(self.cell.begin_shapes_rec(index)).merged()
            if region.is_empty():
                continue
            face, kind = lookup.get(
                (info.layer, info.datatype), ("auxiliary", info.name or "auxiliary")
            )
            semantic = (
                "base_metal"
                if face == "1t1" and kind == "base_metal_gap_wo_grid"
                else f"{face}_{kind}"
            )
            regions[face, kind] = region
            result.append(
                {
                    "name": semantic,
                    "table": "raw_pcell",
                    "layer": semantic,
                    "native_layer": info.layer,
                    "native_datatype": info.datatype,
                    "chip": face,
                    "subtract": kind
                    in {"base_metal_gap", "base_metal_gap_wo_grid", "base_metal_gap_for_EBL"},
                    "helper": kind
                    in {"ground_grid_avoidance", "through_silicon_via_avoidance", "waveguide_path"}
                    or face == "auxiliary",
                    "simulation_junction": False,
                    "geometry": to_shapely(region),
                    "raw": True,
                }
            )
        for face in {f for f, _ in regions if f != "auxiliary"}:
            gap = kdb.Region()
            for kind in ("base_metal_gap", "base_metal_gap_wo_grid", "base_metal_gap_for_EBL"):
                gap += regions.get((face, kind), kdb.Region())
            additions = regions.get((face, "base_metal_addition"), kdb.Region())
            path_metal = regions.get((face, "waveguide_path"), kdb.Region())
            bounded = kdb.Region()
            if not gap.is_empty():
                bounds = gap.bbox().enlarged(100, 100)
                fences = kdb.Region()
                for pin in self.ports():
                    if pin["chip"] != face or pin["interface"] != "electrical":
                        continue
                    angle = math.radians(pin["direction"])
                    # Close the open plane at the port with at most 1 nm contact overlap.
                    center = (pin["position"][0] * 1e9, pin["position"][1] * 1e9)
                    span = (pin["width"] / 2 + pin["gap"] + 10e-9) * 1e9
                    vertices = [
                        kdb.Point(
                            round(center[0] + u * math.cos(angle) - v * math.sin(angle)),
                            round(center[1] + u * math.sin(angle) + v * math.cos(angle)),
                        )
                        for u, v in ((-1, -span), (1, -span), (1, span), (-1, span))
                    ]
                    fences.insert(kdb.Polygon(vertices))
                for polygon in (kdb.Region(bounds) - gap - fences).merged().each():
                    b = polygon.bbox()
                    if (
                        b.left > bounds.left
                        and b.right < bounds.right
                        and b.bottom > bounds.bottom
                        and b.top < bounds.top
                    ):
                        bounded.insert(polygon)
            conductor = (bounded + additions + path_metal).merged()
            semantic = "base_metal" if face == "1t1" else f"{face}_base_metal_gap_wo_grid"
            cuts = gap.merged()
            for name, region, subtract in (("signal", conductor, False), ("slots", cuts, True)):
                if not region.is_empty():
                    result.append(
                        {
                            "name": f"{face}_{name}",
                            "table": "resolved_review",
                            "layer": semantic,
                            "chip": face,
                            "subtract": subtract,
                            "helper": False,
                            "simulation_junction": False,
                            "geometry": to_shapely(region),
                            "raw": False,
                        }
                    )
        return result

    def metadata(self):
        """Native parameters, source, faces and finite conductor review provenance."""
        return {
            "identifier": self.identifier,
            "source": self.session.catalog.require(self.identifier).source,
            "options_native": _plain(self.parse_options()),
            "native_unit": "um",
            "scale_to_m": 1e-6,
            "reference_points_m": self.reference_points(),
            "raw_layers_preserved": True,
            "conductor_policy": "negative gap complement bounded at native port planes; additions and native waveguide polygons",
            "fabrication_released": False,
        }

    def write(self, path):
        """Export native hierarchy with every original layer and verify grid readback."""
        from .export import _write

        return _write([self], path)
