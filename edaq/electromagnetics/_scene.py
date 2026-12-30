"""Resolve revisioned planar layout masks into conductor sheets and solver geometry."""

from collections import defaultdict
from dataclasses import dataclass, replace

import networkx as nx
from shapely import from_wkb, union_all
from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon, box

from .stack import EMDielectric, EMLink, EMMetalLayer, EMStack
from .study import EMFluxSurface, EMMeshBox, EMPort, EMRLPath, EMStudy, EMWavePort

_SIDE = {"left": (0, 0), "right": (0, 2), "bottom": (1, 1), "top": (1, 3)}


def _polygons(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield geometry
    elif hasattr(geometry, "geoms"):
        for item in geometry.geoms:
            yield from _polygons(item)


@dataclass(frozen=True)
class _Scene:
    study: EMStudy
    bounds: tuple
    thickness: float
    conductors: dict
    grounds: tuple
    flux_surfaces: dict
    dielectrics: tuple[EMDielectric, ...]
    conductor_z: dict
    conductor_material: dict
    port_z: dict
    z_bounds: tuple
    links: tuple[EMLink, ...]
    link_contacts: dict
    conductor_nets: dict
    flux_z: float


def _scene(request):
    model = request.model
    if "em_study" not in model:
        raise ValueError("Native solvers need an explicit EMStudy via make_em_request")
    spec = dict(model["em_study"])
    spec["ports"] = tuple(EMPort(**p) for p in spec["ports"])
    spec["flux_surfaces"] = tuple(EMFluxSurface(**s) for s in spec.get("flux_surfaces", ()))
    spec["rl_paths"] = tuple(EMRLPath(**p) for p in spec.get("rl_paths", ()))
    spec["mesh_boxes"] = tuple(EMMeshBox(**b) for b in spec.get("mesh_boxes", ()))
    spec["wave_ports"] = tuple(EMWavePort(**p) for p in spec.get("wave_ports", ()))
    if spec.get("stack") is not None:
        stack_spec = spec["stack"]
        spec["stack"] = EMStack(
            tuple(EMDielectric(**row) for row in stack_spec["dielectrics"]),
            tuple(EMMetalLayer(**row) for row in stack_spec["metals"]),
            tuple(EMLink(**row) for row in stack_spec["links"]),
        )
    study = EMStudy(**spec)
    stack = study.stack or _default_stack(model, study)
    conductors: dict[str, Polygon] = {}
    heights: dict[str, float] = {}
    materials, chip_for, grounds = {}, {}, set()
    footprints = []
    for plane in stack.metals:
        pieces, grounded, bounds = _mask_plane(model, plane)
        footprints.append(bounds)
        for piece in pieces:
            name = f"conductor_{len(conductors) + 1}"
            if any(
                abs(heights[n] - plane.z_m) < 1e-15 and poly.intersects(piece)
                for n, poly in conductors.items()
            ):
                raise ValueError("Touching masks on the same elevation must share a metal plane")
            conductors[name] = piece
            heights[name] = plane.z_m
            chip_for[name] = plane.chip
            materials[name] = {
                "thickness_m": plane.thickness_m,
                "conductivity_s_m": plane.conductivity_s_m,
                "kinetic_inductance_h_sq": plane.kinetic_inductance_h_sq,
                "perfect_conductor": plane.perfect_conductor,
            }
            if piece.intersection(grounded).area > 0:
                grounds.add(name)
    if not conductors:
        raise ValueError("Selected EM layers have no conductor geometry")
    for body in stack.dielectrics:
        x0, y0, _, x1, y1, _ = body.bounds_m
        footprints.append(box(x0, y0, x1, y1))
    z_values = list(heights.values()) + [
        z for body in stack.dielectrics for z in body.bounds_m[2::3]
    ]
    nets = nx.Graph()
    nets.add_nodes_from(conductors)
    contacts = {}
    for link in stack.links:
        a, b = (
            _contact(_at_height(conductors, heights, p[2]), link.name, p[:2])
            for p in (link.points_m[0], link.points_m[-1])
        )
        contacts[link.name] = (a, b)
        for name, polygon in conductors.items():
            if name in (a, b):
                continue
            for start, end in zip(link.points_m[:-1], link.points_m[1:], strict=True):
                height = heights[name]
                if not min(start[2], end[2]) <= height <= max(start[2], end[2]):
                    continue
                if start[2] == end[2]:
                    crossing = LineString([start[:2], end[:2]]).buffer(link.width_m / 2)
                else:
                    t = (height - start[2]) / (end[2] - start[2])
                    crossing = Point(
                        start[0] + t * (end[0] - start[0]), start[1] + t * (end[1] - start[1])
                    )
                if polygon.intersects(crossing):
                    raise ValueError(
                        f"Package link {link.name!r} crosses unrelated electrode {name!r}"
                    )
        nets.add_edge(a, b)
        for x, y, z in link.points_m:
            pad = link.width_m / 2
            footprints.append(box(x - pad, y - pad, x + pad, y + pad))
            z_values.extend((z - pad, z + pad))
    canonical = {}
    for connected in nx.connected_components(nets):
        label = min(connected, key=lambda n: int(n.split("_")[1]))
        canonical.update(dict.fromkeys(connected, label))
    outline = box(*union_all(footprints).bounds)
    bounds = outline.bounds
    z_bounds = min(z_values), max(z_values)
    for xy in study.ground_points_m:
        candidates = _at_height(conductors, heights, xy[2]) if len(xy) == 3 else conductors
        grounds.add(_contact(candidates, "ground", xy[:2]))
    ground_nets = {canonical[n] for n in grounds}
    grounds = {n for n in conductors if canonical[n] in ground_nets}
    port_z = {}
    reserved = set(conductors) | set(contacts)
    names = (
        {p.name for p in study.ports}
        | {w.name for w in study.wave_ports}
        | {s.name for s in study.flux_surfaces}
    )
    if len(reserved) < len(conductors) + len(contacts) or reserved & names:
        raise ValueError("Excitations, conductors, flux surfaces and links need distinct labels")
    magnetic = study.kind in {"inductance", "magnetostatic"}
    sheets: list[tuple[float, Polygon]] = []
    for port in study.ports:
        if port.name in conductors:
            raise ValueError(f"Port name {port.name!r} conflicts with a conductor ID")
        chip = port.chip
        candidates = {
            n: poly for n, poly in conductors.items() if chip is None or chip_for[n] == chip
        }
        if port.z_m is None:
            source = _contact(candidates, port.name, port.signal_m)
            height = heights[source]
        else:
            height = port.z_m
            _contact(_at_height(candidates, heights, height), port.name, port.signal_m)
        port_z[port.name] = height
        coplanar = _at_height(conductors, heights, height)
        source_nets = set()
        for element in _port_elements(port):
            net, crossing = _validate_sheet(element, coplanar, magnetic, canonical)
            source_nets.add(net)
            sheets.append((height, crossing))
        if len(source_nets) != 1:
            raise ValueError(f"CPW port {port.name!r} must share one signal conductor")
    for i, (z, sheet) in enumerate(sheets):
        if any(
            abs(z - oz) < 1e-15 and sheet.intersection(other).area > 1e-22
            for oz, other in sheets[:i]
        ):
            raise ValueError("EM port sheets overlap")
    for wave in study.wave_ports:
        axis, edge = _SIDE[wave.side]
        wave_contacts = []
        for xy in (wave.signal_m, wave.reference_m):
            if abs(xy[axis] - outline.bounds[edge]) > 1e-9:
                raise ValueError(f"Wave port {wave.name!r} voltage path must lie on {wave.side}")
            candidates = (
                conductors if wave.z_m is None else _at_height(conductors, heights, wave.z_m)
            )
            wave_contacts.append(_contact(candidates, wave.name, xy))
        port_z[wave.name] = heights[wave_contacts[0]]
        if heights[wave_contacts[1]] != port_z[wave.name]:
            raise ValueError("Wave port signal and reference need a common elevation")
        if canonical[wave_contacts[0]] == canonical[wave_contacts[1]]:
            raise ValueError(f"Wave port {wave.name!r} needs different signal and reference nets")
    flux_surfaces: dict[str, Polygon] = {}
    if (
        study.flux_surfaces
        and not z_bounds[0] - study.padding_m < study.flux_z_m < z_bounds[1] + study.padding_m
    ):
        raise ValueError("Flux surface must lie inside the solution domain")
    for surface in study.flux_surfaces:
        polygon = box(*surface.bounds_m)
        if not outline.covers(polygon) or surface.name in conductors:
            raise ValueError(f"Invalid chip boundary or conductor label for {surface.name!r}")
        if any(
            polygon.intersection(other).area > 1e-22
            for other in (
                *_at_height(conductors, heights, study.flux_z_m).values(),
                *(p for z, p in sheets if abs(z - study.flux_z_m) < 1e-15),
                *flux_surfaces.values(),
            )
        ):
            raise ValueError(f"Flux surface {surface.name!r} overlaps another EM sheet")
        flux_surfaces[surface.name] = polygon
    return _Scene(
        study,
        bounds,
        z_bounds[1] - z_bounds[0],
        conductors,
        tuple(sorted(grounds)),
        flux_surfaces,
        stack.dielectrics,
        heights,
        materials,
        port_z,
        z_bounds,
        stack.links,
        contacts,
        canonical,
        study.flux_z_m,
    )


def _default_stack(model, study):
    if study.chip not in model["chips"]:
        raise ValueError(f"Unknown EM chip {study.chip!r}")
    chip = model["chips"][study.chip]
    w, h = chip["size"]
    t = chip["thickness"]
    if t is None or min(w, h, t) <= 0:
        raise ValueError("EM substrate requires positive chip dimensions and thickness")
    return EMStack(
        (
            EMDielectric(
                "substrate",
                (-w / 2, -h / 2, -t, w / 2, h / 2, 0),
                study.substrate_permittivity,
                study.loss_tangent,
            ),
        ),
        (
            EMMetalLayer(
                study.chip,
                study.layers,
                0.0,
                study.etch_layers,
                study.ground_plane,
                thickness_m=study.conductor_thickness_m,
                conductivity_s_m=study.conductor_conductivity_s_m,
            ),
        ),
    )


def _mask_plane(model, plane):
    if plane.chip not in model["chips"]:
        raise ValueError(f"Unknown EM chip {plane.chip!r}")
    w, h = model["chips"][plane.chip]["size"]
    local = box(-w / 2, -h / 2, w / 2, h / 2)
    layers = set(plane.layers) | set(plane.etch_layers)
    known = set(model["technology"]["layers"]) | {r["layer"] for r in model["geometry"]}
    if missing := layers - known:
        raise ValueError(f"Unknown EM layout layers {sorted(missing)}")
    for path in model.get("unresolved_paths", ()):
        if path["chip"] == plane.chip and path["layer"] in layers:
            raise ValueError(f"Physical path on {path['component']!r} requires width_m")
    masks = defaultdict(list)
    etched = []
    for row in model["geometry"]:
        if row["chip"] != plane.chip or row["layer"] not in layers:
            continue
        shape = from_wkb(bytes.fromhex(row["wkb"]))
        if (
            not shape.is_valid
            or shape.geom_type not in {"Polygon", "MultiPolygon"}
            or not local.buffer(1e-9).covers(shape)
        ):
            raise ValueError(f"Invalid or out-of-chip EM polygon on {row['layer']!r}")
        if row["layer"] in plane.etch_layers:
            etched.append(shape.intersection(local))
        else:
            masks[row["subtract"]].append(shape.intersection(local))
    etch = union_all(etched)
    cuts = union_all([etch, *masks[True]])
    footprint = local
    if plane.ground_outline_layer is not None:
        shapes = [
            from_wkb(bytes.fromhex(row["wkb"]))
            for row in (*model["geometry"], *model.get("helper_geometry", ()))
            if row["chip"] == plane.chip and row["layer"] == plane.ground_outline_layer
        ]
        if not shapes:
            raise ValueError(f"No ground footprint on {plane.ground_outline_layer!r}")
        footprint = union_all(shapes)
        if not footprint.is_valid or not local.buffer(1e-9).covers(footprint):
            raise ValueError("Invalid process ground-plane footprint")
    ground = footprint.difference(cuts) if plane.ground_plane else Polygon()
    # Metal CPW cutouts describe the clearance envelope including the centre trace.
    positive = union_all(masks[False]).difference(etch)
    metal = translate(positive.union(ground), *plane.origin_m)
    grounded = translate(
        union_all([p for p in _polygons(ground) if p.intersection(footprint.boundary).length > 0]),
        *plane.origin_m,
    )
    return (
        sorted(_polygons(metal), key=lambda p: (p.bounds, p.wkb_hex)),
        grounded,
        translate(local, *plane.origin_m),
    )


def _at_height(conductors, heights, z):
    return {n: p for n, p in conductors.items() if abs(heights[n] - z) < 1e-12}


def _port_elements(port):
    if port.second_gap_m is None:
        return (port,)
    signal, reference = port.second_gap_m
    return (port, replace(port, signal_m=signal, reference_m=reference, second_gap_m=None))


def _validate_sheet(port, conductors, magnetic, canonical):
    endpoints = [_contact(conductors, port.name, xy) for xy in (port.signal_m, port.reference_m)]
    if magnetic and canonical[endpoints[0]] != canonical[endpoints[1]]:
        raise ValueError(f"Current sheet {port.name!r} needs a continuous metal return path")
    if not magnetic and canonical[endpoints[0]] == canonical[endpoints[1]]:
        raise ValueError(f"Port {port.name!r} shorts to its own reference")
    sheet = _sheet(port)
    if any(shape.intersection(sheet).area > 1e-22 for shape in conductors.values()):
        raise ValueError(
            f"Port {port.name!r} sheet overlaps conductor metal. Use edge endpoints and a narrower sheet"
        )
    minimum_contact = (
        port.width_m - min(1e-10, port.width_m / 100) if magnetic else min(1e-9, port.width_m / 10)
    )
    corners = list(sheet.exterior.coords)
    for name, edge in zip(endpoints, ((corners[0], corners[3]), corners[1:3]), strict=True):
        if LineString(edge).intersection(conductors[name]).length < minimum_contact:
            raise ValueError(f"Port {port.name!r} needs an edge contact to {name}")
    return canonical[endpoints[0]], sheet


def _contact(conductors, port_name, xy):
    matches = [name for name, shape in conductors.items() if shape.buffer(1e-9).covers(Point(xy))]
    if len(matches) != 1:
        raise ValueError(f"Port {port_name!r} endpoint {xy!r} must touch one conductor")
    return matches[0]


def _sheet(port):
    x1, y1 = port.signal_m
    x2, y2 = port.reference_m
    length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    offset = port.width_m / (2 * length)
    dx, dy = (y1 - y2) * offset, (x2 - x1) * offset
    return Polygon([(x1 + dx, y1 + dy), (x2 + dx, y2 + dy), (x2 - dx, y2 - dy), (x1 - dx, y1 - dy)])
