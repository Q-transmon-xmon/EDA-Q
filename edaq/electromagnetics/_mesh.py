"""A conformal Gmsh mesh with physical groups preserved through OCC fragments."""

from collections import Counter
from importlib import import_module
from threading import RLock
from uuid import uuid4

from edaq.interfaces.analysis import BackendUnavailable

from ._palace_links import _link_solid
from ._scene import _SIDE, _port_elements, _sheet

_LOCK = RLock()


def _surface(occ, polygon, z_m):
    loops = []
    for ring in (polygon.exterior, *polygon.interiors):
        # OCC orients inner wires when building the face. Give all wires
        # the same winding, including holes in imported ground polygons.
        coords = list(ring.coords)[:-1]
        if not ring.is_ccw:
            coords.reverse()
        points = [occ.addPoint(x * 1e3, y * 1e3, z_m * 1e3) for x, y in coords]
        edges = [occ.addLine(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)]
        loops.append(occ.addCurveLoop(edges))
    return 2, occ.addPlaneSurface(loops)


def _mesh(scene, path):
    try:
        gmsh = import_module("gmsh")
    except (ImportError, OSError) as exc:
        raise BackendUnavailable(
            "Install EDA-Q with its palace extra to generate Gmsh meshes"
        ) from exc
    with _LOCK:
        existing = gmsh.isInitialized()
        if not existing:
            gmsh.initialize([], readConfigFiles=False, interruptible=False)
        model = gmsh.model
        previous = model.getCurrent()
        model.add(f"edaq_{uuid4().hex}")
        settings = {
            "General.Terminal": 0,
            "Mesh.MeshSizeMin": (scene.study.min_element_m or 0) * 1e3,
            "Mesh.MeshSizeMax": scene.study.max_element_m * 1e3,
            "Mesh.MshFileVersion": 2.2,
        }
        old = {name: gmsh.option.getNumber(name) for name in settings}
        try:
            for name, value in settings.items():
                gmsh.option.setNumber(name, value)
            return _build(model, gmsh, scene, path)
        finally:
            model.remove()
            if existing:
                for name, value in old.items():
                    gmsh.option.setNumber(name, value)
                if previous in model.list():
                    model.setCurrent(previous)
            else:
                gmsh.finalize()


def _build(model, gmsh, scene, path):
    occ = model.occ
    bounds = tuple(v * 1e3 for v in scene.bounds)
    pad = scene.study.padding_m * 1e3
    sides = {p.side for p in scene.study.wave_ports}
    ax0, ay0, ax1, ay1 = (
        bounds[i] if side in sides else bounds[i] + sign * pad
        for i, (side, sign) in enumerate((("left", -1), ("bottom", -1), ("right", 1), ("top", 1)))
    )
    z0, z1 = (z * 1e3 for z in scene.z_bounds)
    enclosure = (3, occ.addBox(ax0, ay0, z0 - pad, ax1 - ax0, ay1 - ay0, z1 - z0 + 2 * pad))
    bodies = {}
    for dielectric in scene.dielectrics:
        x, y, z, xmax, ymax, zmax = (v * 1e3 for v in dielectric.bounds_m)
        bodies[dielectric.name] = (3, occ.addBox(x, y, z, xmax - x, ymax - y, zmax - z))
    links = {link.name: _link_solid(occ, link) for link in scene.links}
    surfaces = {
        name: _surface(occ, poly, scene.conductor_z[name])
        for name, poly in scene.conductors.items()
    }
    ports = {
        (port.name, index): _surface(occ, _sheet(element), scene.port_z[port.name])
        for port in scene.study.ports
        for index, element in enumerate(_port_elements(port))
    }
    flux = {name: _surface(occ, poly, scene.flux_z) for name, poly in scene.flux_surfaces.items()}
    sheets = {**surfaces, **ports, **flux}
    tools = [*bodies.values(), *links.values(), *sheets.values()]
    _, fragments = occ.fragment([enclosure], tools)
    occ.synchronize()
    domains = [
        {tag for dim, tag in result if dim == 3}
        for result in fragments[: 1 + len(bodies) + len(links)]
    ]
    all_volumes = domains[0]
    body_volumes = dict(zip(bodies, domains[1 : 1 + len(bodies)], strict=True))
    link_volumes = dict(zip(links, domains[1 + len(bodies) :], strict=True))
    solid = set().union(*link_volumes.values())
    if sum(map(len, link_volumes.values())) != len(solid):
        raise ValueError("Package links intersect in the Gmsh solid model")
    air = all_volumes - set().union(*body_volumes.values()) - solid
    link_faces = {
        name: {tag for _, tag in model.getBoundary([(3, v) for v in tags], oriented=False)}
        for name, tags in link_volumes.items()
    }
    if sum(map(len, link_faces.values())) != len(set().union(*link_faces.values())):
        raise ValueError("Package links touch in the Gmsh solid model")
    sheet_entities = {
        name: {tag for dim, tag in result if dim == 2}
        for name, result in zip(sheets, fragments[len(domains) :], strict=True)
    }
    # An embedded or internal face of a link disappears when removing its
    # volume. Reject physical sheets that would disappear along with it.
    for name, volumes in link_volumes.items():
        internal = {
            face
            for volume in volumes
            for dim, face in (
                *model.getBoundary([(3, volume)], oriented=False),
                *model.mesh.getEmbedded(3, volume),
            )
            if dim == 2
        } - link_faces[name]
        if any(faces & internal for faces in sheet_entities.values()):
            raise ValueError(f"Package link {name!r} cuts through an EM sheet")
    # The link surface is the physical boundary of the excluded metal.
    if solid:
        occ.remove([(3, v) for v in solid], recursive=True)
        occ.synchronize()
    for name, tags in link_faces.items():
        for sheet, faces in sheet_entities.items():
            contact = faces & tags
            if contact and sheet not in scene.link_contacts[name]:
                raise ValueError(f"Package link {name!r} intersects unrelated sheet {sheet!r}")
            if sheet in scene.link_contacts[name] and not contact:
                raise ValueError(f"Package link {name!r} has no conformal footprint on {sheet!r}")
            # The landing footprint is also the exposed underside of the film.
            # Assign it to the pad so every surface has exactly one material.
            tags.difference_update(contact)
    if sum(map(len, sheet_entities.values())) != len(set().union(*sheet_entities.values())):
        raise ValueError("Conductor and port groups overlap after Gmsh fragmentation")

    def group(dim, tags, name):
        if not tags:
            raise ValueError(f"Gmsh produced no entities for {name}")
        tag = model.addPhysicalGroup(dim, sorted(tags))
        model.setPhysicalName(dim, tag, name)
        return tag

    material_tags = {
        name: group(3, tags - solid, f"dielectric_{i}")
        for i, (name, tags) in enumerate(body_volumes.items(), 1)
    }
    volumes = {"air": group(3, air, "air"), "dielectrics": material_tags}
    if "substrate" in material_tags:
        volumes["substrate"] = material_tags["substrate"]
    exterior = Counter(
        tag
        for dim, tag in model.getBoundary(
            [(3, volume) for volume in all_volumes - solid], combined=False, oriented=False
        )
        if dim == 2
    )
    outer_faces = {tag for tag, count in exterior.items() if count == 1}
    outer_faces -= set().union(*link_faces.values(), *sheet_entities.values())
    wave_ports = {}
    for index, port in enumerate(scene.study.wave_ports, 1):
        axis, edge = _SIDE[port.side]
        coordinate = bounds[edge]
        faces = set()
        for tag in outer_faces:
            bbox = model.getBoundingBox(2, tag)
            if max(abs(bbox[axis] - coordinate), abs(bbox[axis + 3] - coordinate)) < 1e-5:
                faces.add(tag)
        wave_ports[port.name] = group(2, faces, f"wave_port_{index}")
        outer_faces -= faces
    outer = group(2, outer_faces, "exterior")
    groups = {
        label: group(2, tags, f"sheet_{index}")
        for index, (label, tags) in enumerate(sheet_entities.items())
    }
    link_tags = {
        name: group(2, tags, f"link_{i}") for i, (name, tags) in enumerate(link_faces.items(), 1)
    }
    conductors = {name: groups[name] for name in surfaces}
    net_tags: dict[str, list[int]] = {}
    for name, tag in conductors.items():
        net_tags.setdefault(scene.conductor_nets[name], []).append(tag)
    for name, tag in link_tags.items():
        landing = scene.link_contacts[name][0]
        net_tags[scene.conductor_nets[landing]].append(tag)
    if scene.study.kind == "capacitance" and (
        scene.study.stack is not None or scene.study.mesh_boxes
    ):
        _refine_terminal_edges(scene, model, sheet_entities)
    _generate_tetrahedra(model, gmsh)
    gmsh.write(str(path))
    return {
        **volumes,
        "outer": outer,
        "conductors": conductors,
        "links": link_tags,
        "nets": net_tags,
        "ports": {port.name: groups[port.name, 0] for port in scene.study.ports},
        "second_port_sheets": {
            port.name: groups[port.name, 1] for port in scene.study.ports if port.second_gap_m
        },
        "flux_surfaces": {name: groups[name] for name in flux},
        "wave_ports": wave_ports,
        "nodes": len(model.mesh.getNodes()[0]),
    }


def _generate_tetrahedra(model, gmsh):
    # Dense coplanar mask vertices can produce zero-volume Delaunay slivers.
    # Regenerate from the CAD model with the HXT tetrahedralizer if necessary.
    current = gmsh.option.getNumber("Mesh.Algorithm3D")
    try:
        for algorithm in dict.fromkeys((current, 10)):
            gmsh.option.setNumber("Mesh.Algorithm3D", algorithm)
            model.mesh.generate(3)
            tets, _ = model.mesh.getElementsByType(4)
            quality = model.mesh.getElementQualities(tets, "minSICN")
            if len(quality) and min(quality) > 1e-12:
                return
            model.mesh.clear()
        raise ValueError("Gmsh could not generate positive-volume tetrahedra for the mask")
    finally:
        gmsh.option.setNumber("Mesh.Algorithm3D", current)


def _refine_terminal_edges(scene, model, sheet_entities):
    # Surface charge is singular at a thin sheet edge. Resolve its width and
    # nearby coplanar gaps without forcing the same small size in the air box.
    fields = model.mesh.field
    maximum = scene.study.max_element_m
    thresholds = []
    for name, polygon in scene.conductors.items():
        if name in scene.grounds:
            continue
        separations = (
            polygon.distance(other)
            for neighbor, other in scene.conductors.items()
            if scene.conductor_nets[neighbor] != scene.conductor_nets[name]
            and abs(scene.conductor_z[name] - scene.conductor_z[neighbor]) < 1e-12
        )
        width = 2 * polygon.area / polygon.length
        gap = min(separations, default=maximum)
        target = max(scene.study.min_element_m or 0, min(maximum / 12, width / 4, gap / 3))
        boundary = model.getBoundary([(2, tag) for tag in sheet_entities[name]], oriented=False)
        distance = fields.add("Distance")
        fields.setNumbers(distance, "CurvesList", [tag for dim, tag in boundary if dim == 1])
        fields.setNumber(distance, "Sampling", 100)
        threshold = fields.add("Threshold")
        fields.setNumber(threshold, "InField", distance)
        fields.setNumber(threshold, "SizeMin", target * 1e3)
        fields.setNumber(threshold, "SizeMax", maximum * 1e3)
        fields.setNumber(threshold, "DistMin", target * 1e3)
        fields.setNumber(threshold, "DistMax", maximum * 1e3)
        thresholds.append(threshold)
    if not thresholds:
        return
    background = fields.add("Min")
    fields.setNumbers(background, "FieldsList", thresholds)
    # Fold requested box levels into the CAD mesh before Palace cracks the
    # internal conducting surfaces. Bounds are in the same assembly frame.
    scales = []
    for box in scene.study.mesh_boxes:
        scale = fields.add("Box")
        fields.setNumber(scale, "VIn", 2.0**-box.levels)
        fields.setNumber(scale, "VOut", 1.0)
        for axis, low, high in zip("XYZ", box.lower_m, box.upper_m, strict=True):
            fields.setNumber(scale, f"{axis}Min", low * 1e3)
            fields.setNumber(scale, f"{axis}Max", high * 1e3)
        scales.append(scale)
    if scales:
        scale = fields.add("Min")
        fields.setNumbers(scale, "FieldsList", scales)
        product = fields.add("MathEval")
        fields.setString(product, "F", f"F{scale} * F{background}")
        background = product
    fields.setAsBackgroundMesh(background)
