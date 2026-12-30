"""COMSOL geometry and material selections for electromagnetic scenes."""

import math
from collections import defaultdict

import numpy as np
from shapely.geometry import LineString, Polygon

from ._scene import _port_elements, _sheet


def _loop_cuts(scene):
    cuts: dict[int, tuple[Polygon, float, int]] = {}
    for index, port in enumerate(scene.study.ports, 1):
        feed = _sheet(port)
        names = [
            name
            for name, shape in scene.conductors.items()
            if scene.conductor_z[name] == scene.port_z[port.name]
            and shape.intersection(feed.boundary).length >= port.width_m * 1.99
        ]
        if len(names) != 1:
            raise ValueError("COMSOL magnetic excitation requires a continuous planar metal return")
        closed = scene.conductors[names[0]].union(feed)
        corners = list(feed.exterior.coords)
        # The first longitudinal edge is on the left of the oriented feed.
        left, right = LineString(corners[:2]), LineString(corners[2:4])
        adjacent = [
            (Polygon(hole), sign)
            for hole in closed.interiors
            for edge, sign in ((left, 1), (right, -1))
            if hole.intersection(edge).length > 0.99 * edge.length
        ]
        if len(adjacent) != 1:
            raise ValueError(f"Magnetic feed {port.name!r} must border one closed loop aperture")
        polygon, sign = adjacent[0]
        if any(
            z == scene.port_z[port.name] and other.intersection(polygon).area > 1e-22
            for other, z, _ in cuts.values()
        ):
            raise ValueError("COMSOL magnetic feeds must have independent loop apertures")
        cuts[index] = polygon, scene.port_z[port.name], sign
    return cuts


def _block(geom, tag, lower, size, types):
    geom.create(tag, "Block")
    obj = geom.feature(tag)
    obj.set("pos", types.JArray(types.JDouble)(lower))
    obj.set("size", types.JArray(types.JDouble)(size))
    return obj


def _link_solid(geom, link, index, types):
    doubles = types.JArray(types.JDouble)
    tags = []
    points = np.array(link.points_m)
    delta_xy = points[-1, :2] - points[0, :2]
    azimuth = math.degrees(math.atan2(delta_xy[1], delta_xy[0]))
    for i, (start, end) in enumerate(zip(points[:-1], points[1:], strict=True)):
        tag = f"link{index}s{i}"
        delta = end - start
        if link.kind == "wirebond":
            geom.create(tag, "Cylinder")
            obj = geom.feature(tag)
            obj.set("r", types.JDouble(link.width_m / 2))
            obj.set("h", types.JDouble(np.linalg.norm(delta)))
            obj.set("axis", doubles(delta))
            obj.set("pos", doubles(start))
        else:
            # Each span ends in half a strip thickness of overlap at the bends.
            horizontal = np.linalg.norm(delta[:2])
            sizes = (horizontal + link.thickness_m, link.width_m, abs(delta[2]) + link.thickness_m)
            if horizontal and abs(delta[2]) > 1e-12:
                raise ValueError("COMSOL airbridge spans require vertical risers and a flat deck")
            center = (start + end) / 2
            if horizontal == 0:
                sizes = (link.thickness_m, link.width_m, abs(delta[2]))
            obj = _block(geom, tag, center, sizes, types)
            obj.set("base", "center")
            obj.set("rot", types.JDouble(azimuth))
        tags.append(tag)
    if link.kind == "wirebond":
        for i, point in enumerate(points[1:-1]):
            tag = f"link{index}j{i}"
            geom.create(tag, "Sphere")
            geom.feature(tag).set("pos", doubles(point))
            geom.feature(tag).set("r", types.JDouble(link.width_m / 2))
            tags.append(tag)
    tag = f"link{index}"
    geom.create(tag, "Union")
    obj = geom.feature(tag)
    obj.selection("input").set(types.JArray(types.JString)(tags))
    obj.set("intbnd", "off")
    obj.set("selresult", "on")
    obj.set("selresultshow", "all")
    return tag


def _polygon(geom, plane, wp, index, polygon, types):
    tags = []
    for k, ring in enumerate((polygon.exterior, *polygon.interiors)):
        tag = f"p{index}r{k}"
        plane.create(tag, "Polygon")
        feature = plane.feature(tag)
        feature.set("source", "table")
        feature.set("table", types.JArray(types.JDouble, 2)(list(ring.coords)[:-1]))
        tags.append(tag)
    tag = tags[0]
    if len(tags) > 1:
        tag = f"diff{index}"
        plane.create(tag, "Difference")
        plane.feature(tag).selection("input").set(tags[0])
        plane.feature(tag).selection("input2").set(types.JArray(types.JString)(tags[1:]))
    sel = f"sel{index}"
    plane.create(sel, "ExplicitSelection")
    plane.feature(sel).selection("selection").set(tag, 1)
    group = f"sheet{index}"
    geom.create(group, "UnionSelection")
    geom.feature(group).set("entitydim", types.JInt(2))
    geom.feature(group).set("input", f"{wp}_{sel}")
    return f"geom1_{group}"


def _outer_faces(comp, lower, upper, types):
    faces = set()
    tol = min(np.subtract(upper, lower)) * 1e-5
    for axis, key in enumerate("xyz"):
        for i, wall in enumerate((lower[axis], upper[axis])):
            tag = f"wall{key}{i}"
            comp.selection().create(tag, "Box")
            selection = comp.selection(tag)
            selection.set("entitydim", types.JInt(2))
            selection.set("condition", "inside")
            for j, coord in enumerate("xyz"):
                selection.set(coord + "min", types.JDouble(lower[j] - tol))
                selection.set(coord + "max", types.JDouble(upper[j] + tol))
            selection.set(key + "min", types.JDouble(wall - tol))
            selection.set(key + "max", types.JDouble(wall + tol))
            selected = selection.entities(2)
            if not len(selected):
                raise RuntimeError(f"COMSOL lost the {tag} exterior boundary")
            faces.update(selected)
    return sorted(faces)


def _geometry(java, scene, types):
    java.component().create("comp1", True)
    comp = java.component("comp1")
    comp.geom().create("geom1", 3)
    geom = comp.geom("geom1")
    geom.lengthUnit("m")
    pad = scene.study.padding_m
    x0, y0, x1, y1 = scene.bounds
    z0, z1 = scene.z_bounds
    lower = (x0 - pad, y0 - pad, z0 - pad)
    upper = (x1 + pad, y1 + pad, z1 + pad)
    _block(geom, "outer", lower, np.subtract(upper, lower), types).set("selresult", "on")
    for index, volume in enumerate(scene.dielectrics, 1):
        lo, hi = volume.bounds_m[:3], volume.bounds_m[3:]
        obj = _block(geom, f"diel{index}", lo, np.subtract(hi, lo), types)
        obj.set("selresult", "on")
    link_tags = {
        link.name: _link_solid(geom, link, i, types) for i, link in enumerate(scene.links, 1)
    }
    planes = defaultdict(list)
    for name, polygon in scene.conductors.items():
        planes[scene.conductor_z[name]].append((name, polygon))
    for port in scene.study.ports:
        for j, element in enumerate(_port_elements(port)):
            name = port.name if j == 0 else ("gap", port.name)
            planes[scene.port_z[port.name]].append((name, _sheet(element)))
    for name, polygon in scene.flux_surfaces.items():
        planes[scene.flux_z].append((name, polygon))
    if scene.study.kind in {"inductance", "magnetostatic"}:
        for index, (polygon, z, _) in _loop_cuts(scene).items():
            planes[z].append((("cut", index), polygon))
    selections: dict[str | tuple, str] = {}
    for i, (z, sheets) in enumerate(planes.items(), 1):
        wp = f"wp{i}"
        geom.create(wp, "WorkPlane")
        geom.feature(wp).set("quickz", types.JDouble(z))
        geom.feature(wp).set("unite", types.JBoolean(True))
        plane = geom.feature(wp).geom()
        for name, polygon in sheets:
            selections[name] = _polygon(geom, plane, wp, len(selections) + 1, polygon, types)
    geom.run()
    ids = types.JArray(types.JInt)
    comp.selection().create("exterior", "Explicit")
    comp.selection("exterior").geom("geom1", 2)
    comp.selection("exterior").set(ids(_outer_faces(comp, lower, upper, types)))
    solids = {
        int(d) for tag in link_tags.values() for d in comp.selection(f"geom1_{tag}_dom").entities(3)
    }
    domains = set(comp.selection("geom1_outer_dom").entities(3)) - solids
    comp.selection().create("medium", "Explicit")
    comp.selection("medium").geom("geom1", 3)
    comp.selection("medium").set(ids(sorted(domains)))
    for name, tag in link_tags.items():
        selections[name] = f"geom1_{tag}_bnd"
    for name, selection in selections.items():
        if not len(comp.selection(selection).entities(2)):
            raise RuntimeError(f"COMSOL lost the geometry selection for {name!r}")
    vacuum = set(domains)
    materials = []
    for index, volume in enumerate(scene.dielectrics, 1):
        selected = domains.intersection(comp.selection(f"geom1_diel{index}_dom").entities(3))
        vacuum -= selected
        materials.append(
            (
                f"mat{index}",
                volume.name,
                selected,
                volume.relative_permittivity,
                volume.loss_tangent,
            )
        )
    materials.append(("vacuum", "Vacuum", vacuum, 1, 0))
    for tag, label, selected, er, loss in materials:
        if not selected:
            continue
        comp.material().create(tag, "Common")
        material = comp.material(tag)
        material.label(label)
        material.selection().set(ids(sorted(selected)))
        props = material.propertyGroup("def")
        perm = str(er)
        if loss and scene.study.kind in {"driven", "eigenmode"}:
            perm = f"{er}*(1-{loss}*i)"
        props.set("relpermittivity", perm)
        props.set("relpermeability", "1")
        props.set("electricconductivity", "0[S/m]")
    return comp, selections
