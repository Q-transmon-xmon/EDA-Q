"""Restricted native Metal grid assembly for interface/scale qualification.

This strategy exercises topology-driven connectors, native two-terminal
capacitors, electrical CPW links and flip-chip readout resonators. Package,
drive/flux fanout and fabrication-junction synthesis are deliberately separate
qualification work, documented in qiskit_metal_compatibility.md.
"""

import copy
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import klayout.db as kdb
from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree

from edaq.core import Design
from edaq.devices.metal_component import import_metal_component
from edaq.devices.metal_profiles import SQUID_POCKET_MODELS
from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal.export import write_review_geometry
from edaq.pdk.metal.runtime import MetalSession
from edaq.pdk.qfoundry import to_region
from edaq.pdk.technology import require_backend
from edaq.topology import generate_topology
from edaq.topology.graph import TopologyGraph

PROFILES = ("TransmonPocket6", "TransmonCross", "TransmonStar")
GRID_MODELS = (*PROFILES, "TransmonPocketTeeth")
OPPOSITE = {"N": "S", "S": "N", "E": "W", "W": "E"}


def _direction(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    if abs(dx) == 1 and dy == 0:
        return "E" if dx > 0 else "W"
    if abs(dy) == 1 and dx == 0:
        return "N" if dy > 0 else "S"
    raise ValueError("Metal grid prototype accepts only unit cardinal-neighbor edges")


def _qubit_options(profile, directions):
    if profile in SQUID_POCKET_MODELS:
        mapping = {"N": (0, 1), "S": (0, -1), "E": (1, 1), "W": (-1, 1)}
        return {
            "connection_pads": {
                d: {"loc_W": mapping[d][0], "loc_H": mapping[d][1]} for d in sorted(directions)
            }
        }
    if profile == "TransmonCross":
        cross_mapping: dict[str, Any] = {"W": 0, "N": 90, "E": 180, "S": 270}
        return {
            "connection_pads": {
                d: {"connector_location": cross_mapping[d]} for d in sorted(directions)
            }
        }
    if profile == "TransmonStar":
        star_mapping: dict[str, Any] = {"E": 0, "N": 2, "W": 4, "S": 6}
        return {
            "num_points": 8,
            "junction_arm_index": 7,
            "connection_pads": {d: {"arm_index": star_mapping[d]} for d in sorted(directions)},
        }
    raise ValueError(f"No qualified grid connector profile for {profile!r}")


def _pins(cell):
    return {p["name"]: p for p in cell.ports()}


def _parts(rows):
    region = kdb.Region()
    for row in rows:
        if not row["helper"] and not row["subtract"]:
            region += to_region(row["geometry"])
    region.merge()
    return [
        Polygon(
            [(p.x * 1e-9, p.y * 1e-9) for p in poly.each_point_hull()],
            [
                [(p.x * 1e-9, p.y * 1e-9) for p in poly.each_point_hole(i)]
                for i in range(poly.holes())
            ],
        )
        for poly in region.each()
    ]


@dataclass
class MetalGridPrototype:
    design: Design
    session: MetalSession
    graph: TopologyGraph
    cells: dict
    rows: dict
    routes: list
    projections: list
    profiles: dict

    def verify(self):
        """Compare intended conductor joins with actual integer-grid geometry."""
        errors = []
        current = self.design.geometry.polygons
        if set(current.component_name) != set(self.rows):
            errors.append("v4 component geometry differs from the qualified native assembly")
        for name, rows in self.rows.items():
            imported = list(current[current.component_name == name].itertuples())
            if len(imported) != len(rows) or any(
                a.geometry.wkb != b["geometry"].wkb
                or bool(a.subtract) != b["subtract"]
                or bool(a.helper) != b["helper"]
                or a.chip != b["chip"]
                for a, b in zip(imported, rows, strict=True)
            ):
                errors.append(f"{name}: v4 geometry changed; rebuild and requalify the assembly")
        shapes: list[Polygon] = []
        owners: list[str] = []
        chips: list[str] = []
        indices: dict[str, list[int]] = {}
        for name, rows in self.rows.items():
            indices[name] = []
            for shape in _parts(rows):
                indices[name].append(len(shapes))
                shapes.append(shape)
                owners.append(name)
                chips.append(rows[0]["chip"])
        parent = list(range(len(shapes)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def join(i, j):
            parent[find(i)] = find(j)

        endpoint_checks = 0
        for route in self.routes:
            route_name = route["name"]
            if len(indices[route_name]) != 1:
                errors.append(f"{route_name}: CPW is not one continuous conductor")
                continue
            route_index = indices[route_name][0]
            for native_pin, endpoint in zip(("start", "end"), route["endpoints"], strict=True):
                name, pin_name = endpoint
                pin, rp = (
                    _pins(self.cells[name])[pin_name],
                    _pins(self.cells[route_name])[native_pin],
                )
                matching = [
                    i for i in indices[name] if shapes[i].distance(Point(pin["position"])) <= 2e-9
                ]
                if len(matching) != 1:
                    errors.append(
                        f"{route_name}: endpoint {name}.{pin_name} has {len(matching)} conductor matches"
                    )
                    continue
                if math.dist(pin["position"], rp["position"]) > 1e-9:
                    errors.append(f"{route_name}: endpoint position mismatch")
                if abs((pin["direction"] - rp["direction"]) % 360 - 180) > 1e-6:
                    errors.append(f"{route_name}: endpoint direction mismatch")
                if abs(pin["width"] - rp["width"]) > 1e-9:
                    errors.append(f"{route_name}: endpoint width mismatch; taper required")
                if shapes[route_index].distance(shapes[matching[0]]) > 2e-9:
                    errors.append(f"{route_name}: open conductor joint")
                join(route_index, matching[0])
                endpoint_checks += 1

        spacing = self.design.pdk.technology.rules.min_space
        tree = STRtree(shapes)
        pairs_checked = 0
        for i, shape in enumerate(shapes):
            x0, y0, x1, y1 = shape.bounds
            for candidate in tree.query(
                box(x0 - spacing, y0 - spacing, x1 + spacing, y1 + spacing)
            ):
                j = int(candidate)
                if j <= i or chips[i] != chips[j] or find(i) == find(j):
                    continue
                pairs_checked += 1
                distance = shape.distance(shapes[j])
                if distance < spacing - 2e-9:
                    errors.append(
                        f"Unintended conductor proximity: {owners[i]}/{owners[j]}, {distance:.9g} m"
                    )
        for left, right, position in self.projections:
            point = Point(position)
            if not any(shapes[i].covers(point) for i in indices[left]):
                errors.append(f"{left}: readout projection is outside actual island metal")
            if not any(shapes[i].covers(point) for i in indices[right]):
                errors.append(f"{right}: readout projection is outside actual patch metal")
        errors.extend(self.design.connectivity.validate())
        for name, profile in self.profiles.items():
            required = {
                _direction(self.graph.positions[name], self.graph.positions[b if a == name else a])
                for a, b in self.graph.edges
                if name in (a, b)
            }
            if set(_pins(self.cells[name])) != required:
                errors.append(f"{name}/{profile}: connector set differs from topology")
        return {
            "scope": "Native grid coupling/readout interface prototype; no package or drive/flux fanout",
            "qubits": len(self.graph.nodes),
            "topology_edges": len(self.graph.edges),
            "qubit_profiles": dict(self.profiles),
            "couplers": len(self.graph.edges),
            "cpw_routes": len(self.routes),
            "resonators": len(self.projections),
            "endpoint_checks": endpoint_checks,
            "nearby_conductor_pairs_checked": pairs_checked,
            "independent_conductor_groups": len({find(i) for i in parent}),
            "minimum_space_m": spacing,
            "errors": errors,
            "geometry_passed": not errors,
            "native_junctions_are_simulation_only": True,
            "fabrication_released": False,
            "full_q36_reproduction": False,
        }

    def write(self, output):
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        report = self.verify()
        self.graph.save(output / "topology.json")
        (output / "connectivity.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "nets": {n: asdict(v) for n, v in self.design.connectivity.nets.items()},
                    "field_links": {
                        n: asdict(v) for n, v in self.design.connectivity.field_links.items()
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        report["provenance"] = self.design.pdk.provenance()
        report["readback"] = []
        if report["geometry_passed"]:
            rows = [r for group in self.rows.values() for r in group]
            report["readback"] = [
                write_review_geometry(rows, output / f"layout.{ext}") for ext in ("gds", "oas")
            ]
        (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        if not report["geometry_passed"]:
            raise ValueError(f"Metal prototype geometry failed: {report['errors'][:5]}")
        return report

    def preview(self, path, *, title=None, carrier_title=None):
        """Draw the actual imported polygons on each die, in millimetres."""
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import PathPatch
        from matplotlib.path import Path as PlotPath
        from shapely.geometry.polygon import orient

        fig, axes = plt.subplots(1, 2, figsize=(16, 8), constrained_layout=True)
        for ax, chip in zip(axes, ("main", "carrier"), strict=True):
            for subtract in (True, False):
                for name, rows in self.rows.items():
                    model = self.cells[name].identifier
                    color = (
                        "#e4e8eb"
                        if subtract
                        else (
                            "#d58730"
                            if model.endswith("CapNInterdigital")
                            else (
                                "#437fa9"
                                if ".qubits." in model
                                else "#2b927c" if ".resonators." in model else "#475963"
                            )
                        )
                    )
                    for row in rows:
                        if (
                            row["chip"] != chip
                            or row["helper"]
                            or row["subtract"] != subtract
                            or row["geometry"].area == 0
                        ):
                            continue
                        geometry = row["geometry"]
                        for part in (
                            [geometry] if geometry.geom_type == "Polygon" else geometry.geoms
                        ):
                            poly = orient(part)
                            vertices, codes = [], []
                            for ring in (poly.exterior, *poly.interiors):
                                points = [(x * 1e3, y * 1e3) for x, y in ring.coords]
                                vertices.extend(points)
                                codes.extend(
                                    [
                                        PlotPath.MOVETO,
                                        *([PlotPath.LINETO] * (len(points) - 2)),
                                        PlotPath.CLOSEPOLY,
                                    ]
                                )
                            ax.add_patch(
                                PathPatch(
                                    PlotPath(vertices, codes), facecolor=color, edgecolor="none"
                                )
                            )
            ax.autoscale_view()
            ax.set_aspect("equal")
            ax.set_xlabel("x / mm")
            ax.set_ylabel("y / mm")
            ax.set_title(
                "Quantum die: native qubits, capacitors, CPW"
                if chip == "main"
                else carrier_title or "Carrier die: native flip-chip readout resonators"
            )
            if chip == "main":
                for name in self.graph.nodes:
                    p = self.cells[name].component.parse_options()
                    ax.text(
                        float(p.pos_x) * self.session.scale * 1e3,
                        float(p.pos_y) * self.session.scale * 1e3 + 0.48,
                        name + " " + self.profiles[name].removeprefix("Transmon"),
                        ha="center",
                        fontsize=6,
                    )
        fig.suptitle(
            title
            or "Metal grid interface prototype | geometry defaults | package/control fanout pending",
            fontsize=12,
        )
        fig.savefig(path, dpi=180)
        plt.close(fig)


def build_metal_grid_prototype(
    graph=None,
    *,
    provider=None,
    pitch=2e-3,
    profiles=PROFILES,
    coupler_options=None,
    qubit_adapter=None,
    resonator_options=None,
    route_radius=25e-6,
):
    """Native fixed-capacitor grid; profiles cycle or a dict selects each node.

    No claim of frequency/coupling calibration or complete packaged Q36. Real
    geometry is checked after placement; too-small pitch fails verification.
    """
    graph = graph or generate_topology("grid", rows=6, columns=6)
    if not graph.positions or not math.isfinite(pitch) or pitch <= 0:
        raise ValueError("A positive pitch and explicit logical positions are required")
    if not math.isfinite(route_radius) or route_radius <= 0:
        raise ValueError("A finite positive route radius is required")
    generated_names = {"R_" + n for n in graph.nodes} | {
        f"{prefix}{i:03d}{suffix}"
        for i in range(len(graph.edges))
        for prefix, suffix in (("C", ""), ("L", "a"), ("L", "b"))
    }
    if set(graph.nodes) & generated_names:
        raise ValueError("A topology node name collides with a generated component name")
    if isinstance(profiles, dict):
        selected = dict(profiles)
        if set(selected) != set(graph.nodes):
            raise ValueError("Profiles must select every topology node")
    else:
        if not profiles:
            raise ValueError("At least one qubit profile is required")
        selected = {n: profiles[i % len(profiles)] for i, n in enumerate(graph.nodes)}
    provider = provider or MetalProvider()
    require_backend(provider)
    session = MetalSession(provider.catalog)
    session.design.chips["carrier"] = copy.deepcopy(session.design.chips["main"])
    cells, routes, projections = {}, [], []
    active: dict[str, set[str]] = {n: set() for n in graph.nodes}
    for a, b in graph.edges:
        d = _direction(graph.positions[a], graph.positions[b])
        active[a].add(d)
        active[b].add(OPPOSITE[d])
    xmax = max(x for x, _ in graph.positions.values())
    xmin = min(x for x, _ in graph.positions.values())
    ymax = max(y for _, y in graph.positions.values())
    ymin = min(y for _, y in graph.positions.values())
    positions = {
        n: ((x - (xmax + xmin) / 2) * pitch, (y - (ymax + ymin) / 2) * pitch)
        for n, (x, y) in graph.positions.items()
    }
    size = ((xmax - xmin + 2) * pitch, (ymax - ymin + 2) * pitch)
    design = Design("metal_grid_interface_prototype", chip_size=size, pdk=provider)
    design.chips["main"].update(material="unspecified", thickness=None)
    design.add_chip("carrier", size, material="unspecified", thickness=None)

    for name in graph.nodes:
        x, y = positions[name]
        options = _qubit_options(selected[name], active[name])
        cells[name] = session.create(
            f"metal.qubits.{selected[name]}",
            name=name,
            options={**options, "pos_x": f"{x}m", "pos_y": f"{y}m"},
        )
        if qubit_adapter is not None:
            qubit_adapter(session, cells[name])
        # Select a point strictly inside native island metal, never a pin-name
        # approximation. Pocket6 has a void at the origin between its two pads.
        anchor = (x, y + (60e-6 if selected[name] in SQUID_POCKET_MODELS else 0))
        resonator = "R_" + name
        cells[resonator] = session.create(
            "metal.resonators.ReadoutResFC",
            name=resonator,
            options=provider.component_options(
                "metal.resonators.ReadoutResFC",
                options={
                    **(resonator_options or {}),
                    "pos_x": f"{anchor[0]}m",
                    "pos_y": f"{anchor[1]}m",
                    "chip": "carrier",
                },
            ),
        )
        projections.append((name, resonator, anchor))

    def connect(name, left, right, horizontal):
        a, b = _pins(cells[left[0]])[left[1]], _pins(cells[right[0]])[right[1]]
        if abs(a["width"] - b["width"]) > 1e-9 or abs(a["gap"] - b["gap"]) > 1e-9:
            raise ValueError("Native endpoint cross-sections differ; a qualified taper is required")
        s, t = a["position"], b["position"]
        if horizontal:
            mid = (s[0] + t[0]) / 2
            points = [s, (mid, s[1]), (mid, t[1]), t]
        else:
            mid = (s[1] + t[1]) / 2
            points = [s, (s[0], mid), (t[0], mid), t]
        points = [p for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 1e-12]
        if (
            len(points) > 2
            and min(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))
            < 2 * route_radius - 1e-12
        ):
            raise ValueError(
                f"{name}: native CPW bend radius does not fit; increase pitch/change access"
            )
        cells[name] = session.create(
            "metal.tlines.PolylineCPW",
            name=name,
            options={
                "points": [[x / session.scale, y / session.scale] for x, y in points],
                "trace_width": f"{a['width']}m",
                "trace_gap": f"{a['gap']}m",
                "fillet": f"{route_radius}m",
            },
        )
        for pin, endpoint in zip(("start", "end"), (left, right), strict=True):
            session.design.connect_pins(
                cells[endpoint[0]].component.id, endpoint[1], cells[name].component.id, pin
            )
        routes.append(
            {
                "name": name,
                "endpoints": (left, right),
                "points_m": points,
                "radius_m": route_radius,
                "width_m": a["width"],
                "gap_m": a["gap"],
            }
        )

    for i, (a, b) in enumerate(graph.edges):
        direction = _direction(graph.positions[a], graph.positions[b])
        # Orient the native capacitor, whose origin is at its north pin.
        horizontal = direction in {"E", "W"}
        left, right = sorted((a, b), key=lambda n: positions[n][0 if horizontal else 1])
        axis = 0 if horizontal else 1
        midpoint = tuple((positions[a][j] + positions[b][j]) / 2 for j in (0, 1))
        options = {**(coupler_options or {}), "orientation": 90 if horizontal else 0}
        probe = session.create("metal.lumped.CapNInterdigital", name=f"C{i:03d}", options=options)
        pin_positions = [p["position"] for p in probe.ports()]
        offset = tuple(midpoint[j] - sum(p[j] for p in pin_positions) / 2 for j in (0, 1))
        probe.component.options.update(pos_x=f"{offset[0]}m", pos_y=f"{offset[1]}m")
        probe.component.rebuild()
        cells[probe.component.name] = probe
        low, high = sorted(probe.ports(), key=lambda p: p["position"][axis])
        forward = "E" if horizontal else "N"
        connect(f"L{i:03d}a", (left, forward), (probe.component.name, low["name"]), horizontal)
        connect(
            f"L{i:03d}b",
            (probe.component.name, high["name"]),
            (right, OPPOSITE[forward]),
            horizontal,
        )

    rows = {n: c.geometry() for n, c in cells.items()}
    for name, native in cells.items():
        chip = rows[name][0]["chip"]
        import_metal_component(design, native, name=name, chip=chip)
    for route in routes:
        name = route["name"]
        design.add_net(
            name,
            "coupling_cpw",
            [route["endpoints"][0], (name, "start"), (name, "end"), route["endpoints"][1]],
            chip="main",
        )
    for name, native in cells.items():
        if native.identifier == "metal.lumped.CapNInterdigital":
            design.connectivity.add_field_link(
                "INTERNAL_" + name,
                (name, "north_end"),
                (name, "south_end"),
                kind="planar_capacitive",
                metadata={
                    "native_model": "CapNInterdigital",
                    "internal_device_relation": True,
                    "capacitance": None,
                    "calibrated": False,
                },
            )
    for left, right, position in projections:
        for name in (left, right):
            design.get_component(name).add_terminal(
                "readout_projection",
                position,
                0,
                interface="capacitive_projection",
                unused="required",
                role="readout",
            )
        design.connectivity.add_field_link(
            "RO_" + left,
            (left, "readout_projection"),
            (right, "readout_projection"),
            kind="capacitive_projection",
            metadata={"anchor": "Actual island/patch interior", "calibrated": False},
        )
    design.metadata["qualification"] = "native_interface_prototype"
    design.metadata["topology"] = {
        "logical_graph": asdict(graph),
        "qubit_profiles": selected,
        "coupler": "metal.lumped.CapNInterdigital",
        "coupler_options": coupler_options or {},
    }
    design.metadata["placement"] = positions
    design.metadata["internal_coupling"] = {
        "CapNInterdigital": "Two distinct CPW conductor nodes, internally capacitively coupled; not one DC net",
        "qubit_connectors": "Native pad/claw-to-island capacitance; uncalibrated",
    }
    return MetalGridPrototype(design, session, graph, cells, rows, routes, projections, selected)
