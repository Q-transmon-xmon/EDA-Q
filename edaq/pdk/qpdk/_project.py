"""Topology-first QPDK profile of native Xmons and double-open CPWs."""

import math

from edaq.layout.placement import place_topology


def _validate(spec, graph, schema_version):
    known = {"backend", "pitch_m", "pdk_revision", "chip_size_m", "rotations_deg"}
    if extra := spec.keys() - known:
        raise ValueError(f"Unknown QPDK profile fields {sorted(extra)}")
    pitch = spec.get("pitch_m")
    if type(pitch) not in (float, int) or not math.isfinite(pitch) or pitch <= 0:
        raise ValueError("QPDK pitch_m must be a finite positive length in metres")
    size = spec.get("chip_size_m", ())
    if (
        not isinstance(size, (tuple, list))
        or len(size) != 2
        or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
            for v in size
        )
    ):
        raise ValueError("QPDK chip_size_m needs two finite positive lengths in metres")
    rotations = spec.get("rotations_deg", {})
    if (
        not isinstance(rotations, dict)
        or rotations.keys() - set(graph.nodes)
        or any(isinstance(v, bool) or v not in (0, 90, 180, 270) for v in rotations.values())
    ):
        raise ValueError("QPDK rotations_deg requires known nodes and cardinal rotations")
    if not graph.edges:
        raise ValueError("The QPDK coupling profile requires at least one edge")


def _export(name, graph, spec, provider, output):
    from edaq.core import Design
    from edaq.devices.qpdk_component import QPDKComponent

    from .runtime import export_qpdk_layout

    size = tuple(spec["chip_size_m"])
    design = Design(name, chip_size=size, pdk=provider)
    places = place_topology(graph, pitch=spec["pitch_m"])
    design.metadata.update(
        topology={"nodes": list(graph.nodes), "edges": list(graph.edges)}, placement=places
    )
    coupling = {"role": "coupling", "interface": "capacitive", "unused": "internal"}
    for node, (x, y) in places.items():
        component = design.add_component(
            QPDKComponent,
            node,
            element="xmon_transmon",
            terminal_bindings={
                port: coupling for port in ("top_arm", "right_arm", "bottom_arm", "left_arm")
            },
            pos_x=x,
            pos_y=y,
            rotation=spec.get("rotations_deg", {}).get(node, 0),
        )
        design.add_net(
            f"island_{node}",
            "qubit_island",
            [(node, port) for port in component.terminals],
            chip="main",
        )

    gap = provider.technology.profile("coupling").gap
    used = set()
    for index, (left, right) in enumerate(graph.edges):
        x0, y0 = places[left]
        x1, y1 = places[right]
        if (x0 == x1) == (y0 == y1):
            raise ValueError(f"{left}/{right}: native straight CPW needs distinct aligned nodes")
        dx, dy = (x1 > x0) - (x1 < x0), (y1 > y0) - (y1 < y0)
        angle = math.degrees(math.atan2(dy, dx)) % 360
        arms = []
        for node, direction in ((left, angle), (right, (angle + 180) % 360)):
            arm = next(
                p for p in design.get_component(node).terminals.values() if p.direction == direction
            )
            if arm.name == "bottom_arm":
                raise ValueError(f"{node}: bottom_arm borders the SQUID, rotate the Xmon")
            if (node, arm.name) in used:
                raise ValueError(f"{node}.{arm.name}: multiple edges on one native arm")
            used.add((node, arm.name))
            arms.append(arm)
        a, b = arms
        length = (
            (b.position[0] - a.position[0]) * dx + (b.position[1] - a.position[1]) * dy - 2 * gap
        )
        if length <= 0:
            raise ValueError(f"{left}/{right}: facing Xmon arms leave no space for the CPW")
        route = f"cpw_{index:03d}"
        design.add_component(
            QPDKComponent,
            route,
            element="straight_double_open",
            terminal_bindings={port: coupling for port in ("o1", "o2")},
            native_options={"length": round(length * 1e6, 3), "cross_section": "cpw"},
            pos_x=a.position[0] + dx * gap,
            pos_y=a.position[1] + dy * gap,
            rotation=angle,
        )
        design.add_net(route, "coupling_line", [(route, "o1"), (route, "o2")], chip="main")
        for arm, port in zip(arms, ("o1", "o2"), strict=True):
            design.add_capacitive_link(
                f"{route}_{port}", (arm.component, arm.name), (route, port), gap=gap
            )
    if errors := design.connectivity.validate():
        raise ValueError(", ".join(errors))
    bounds = design.geometry.polygons.total_bounds
    if any(abs(v) > size[i % 2] / 2 for i, v in enumerate(bounds)):
        raise ValueError("QPDK devices or CPWs extend beyond chip_size_m")
    if output is None:
        return design, {}
    for extension in ("gds", "oas"):
        export_qpdk_layout(design, output / f"layout.{extension}")
    layers = provider.technology.layers
    return design, {
        "main": {
            "files": {"gds": "layout.gds", "oas": "layout.oas"},
            "cell": "QPDK_MAIN",
            "size_m": size,
            "positive_layers": [(layers["base_metal"].layer, layers["base_metal"].datatype)],
            "negative_layers": [(layers["M1_ETCH"].layer, layers["M1_ETCH"].datatype)],
            "ground_plane": True,
        }
    }
