"""AEDT model geometry for planar films, stack volumes and package interconnects."""

import math
from collections import defaultdict


def _required(value, activity):
    if value is False or value is None:
        raise RuntimeError(f"AEDT could not {activity}")
    return value


def _mm(values):
    return [float(value * 1000) for value in values]


def _polygon(modeler, ring, name, z):
    return _required(
        modeler.create_polyline(
            [_mm((*xy, z)) for xy in list(ring.coords)[:-1]],
            name=name,
            close_surface=True,
            cover_surface=True,
        ),
        f"create sheet {name}",
    )


def _box(model, bounds, name, material):
    start, end = bounds[:3], bounds[3:]
    return _required(
        model.create_box(
            _mm(start),
            _mm([b - a for a, b in zip(start, end, strict=True)]),
            name=name,
            material=material,
        ),
        f"create {name}",
    )


def _outer_bounds(scene):
    x0, y0, x1, y1 = scene.bounds
    z0, z1 = scene.z_bounds
    pad = scene.study.padding_m
    sides = {wave.side for wave in scene.study.wave_ports}
    return (
        x0 if "left" in sides else x0 - pad,
        y0 if "bottom" in sides else y0 - pad,
        z0 - pad,
        x1 if "right" in sides else x1 + pad,
        y1 if "top" in sides else y1 + pad,
        z1 + pad,
    )


def _cut(model, blanks, tools):
    if tools:
        _required(
            model.subtract(blanks, tools, keep_originals=True), f"subtract {tools} from {blanks}"
        )


def _airbridge(model, link, name, material):
    # Three prisms with a continuous rectangular deck and vertical posts.
    start, upper_start, upper_end, end = link.points_m
    dx, dy = upper_end[0] - upper_start[0], upper_end[1] - upper_start[1]
    length = (dx**2 + dy**2) ** 0.5
    ux, uy = dx / length, dy / length
    w, t = link.width_m, link.thickness_m
    solids = []
    for i, (cx, cy, z0, z1, longitudinal) in enumerate(
        (
            (
                (start[0] + end[0]) / 2,
                (start[1] + end[1]) / 2,
                upper_start[2] - t / 2,
                upper_start[2] + t / 2,
                length + t,
            ),
            (*start[:2], start[2], upper_start[2] - t / 2, t),
            (*end[:2], end[2], upper_end[2] - t / 2, t),
        )
    ):
        points = [
            _mm((cx + a * ux - b * uy, cy + a * uy + b * ux, z0))
            for a, b in (
                (-longitudinal / 2, -w / 2),
                (longitudinal / 2, -w / 2),
                (longitudinal / 2, w / 2),
                (-longitudinal / 2, w / 2),
            )
        ]
        solid = _required(
            model.create_polyline(
                points,
                name=name if not i else f"{name}_post{i}",
                close_surface=True,
                cover_surface=True,
                material=material,
            ),
            f"create airbridge {link.name}",
        )
        _required(model.sweep_along_vector(solid.name, _mm((0, 0, z1 - z0))), "extrude bridge")
        solids.append(solid.name)
    _required(model.unite(solids), "join airbridge posts to deck")
    return solids[0]


def _geometry(app, scene, hfss):
    study, model = scene.study, app.modeler
    model.model_units = "mm"
    volumes = []
    for i, domain in enumerate(scene.dielectrics, 1):
        mat = _required(app.materials.add_material(f"EDAQ_dielectric_{i}"), "define dielectric")
        mat.permittivity = domain.relative_permittivity
        mat.dielectric_loss_tangent = domain.loss_tangent
        volumes.append(_box(model, domain.bounds_m, f"dielectric_{i}", mat.name).name)
    bounds = _outer_bounds(scene)
    conductor_mats: dict[float, str] = {}

    def conductor_material(sigma):
        if sigma not in conductor_mats:
            mat = _required(
                app.materials.add_material(f"EDAQ_metal_{len(conductor_mats) + 1}"),
                "define conductor",
            )
            mat.conductivity = sigma
            conductor_mats[sigma] = mat.name
        return conductor_mats[sigma]

    if hfss:
        outer = _box(model, bounds, "air", "vacuum")
        sides = {
            "left": (0, bounds[0]),
            "right": (0, bounds[3]),
            "bottom": (1, bounds[1]),
            "top": (1, bounds[4]),
        }
        wave_planes = [sides[wave.side] for wave in study.wave_ports]
        outer_faces = [
            face.id
            for face in outer.faces
            if not any(
                all(abs(vertex.position[axis] - coord * 1000) < 1e-7 for vertex in face.vertices)
                for axis, coord in wave_planes
            )
        ]
        _cut(model, outer.name, volumes)
        boundary = (
            app.assign_radiation_boundary_to_faces(outer_faces)
            if study.boundary == "absorbing"
            else app.assign_perfecte_to_sheets(outer_faces, name="enclosure")
        )
        _required(boundary, "assign outer boundary")
    elif study.kind == "capacitance" and study.boundary == "pec":
        # Q3D's exterior is open. A grounded hollow metal volume puts its *inner*
        # faces at the six coordinates used by the HFSS/Palace/COMSOL enclosure.
        wall = study.padding_m / 10
        shell = _box(
            model,
            tuple(v - wall if i < 3 else v + wall for i, v in enumerate(bounds)),
            "enclosure",
            "copper",
        )
        cavity = _box(model, bounds, "cavity_tool", "vacuum")
        _required(model.subtract(shell.name, cavity.name, keep_originals=False), "hollow enclosure")
        _required(
            app.assign_net(shell.name, net_name="enclosure_ground", net_type="Ground"),
            "ground enclosure",
        )

    pec, solids = [], []
    for name, poly in scene.conductors.items():
        z, physical = scene.conductor_z[name], scene.conductor_material[name]
        sheet = _polygon(model, poly.exterior, name, z)
        for i, hole in enumerate(poly.interiors, 1):
            tool = _polygon(model, hole, f"{name}_hole{i}", z)
            _required(model.subtract(sheet.name, tool.name, keep_originals=False), f"cut {name}")
        normal_solid = (
            hfss
            and study.kind == "eigenmode"
            and study.stack is not None
            and not physical.get("perfect_conductor")
            and not physical["kinetic_inductance_h_sq"]
        )
        if hfss and not normal_solid:
            lk = physical["kinetic_inductance_h_sq"]
            if lk:
                # AEDT checks the expression at Freq=0 while creating this
                # boundary. Every requested positive frequency uses X=omega*Lk.
                _required(
                    app.assign_impedance_to_sheet(
                        name,
                        name=f"film_{name}",
                        resistance=0,
                        reactance=(
                            math.tau * study.target_hz * lk
                            if study.kind == "eigenmode"
                            else f"{math.tau * lk:.16g}*if(Freq>0Hz,Freq,{study.target_hz:.16g}Hz)/1Hz"
                        ),
                    ),
                    f"assign sheet kinetic inductance {name}",
                )
            elif study.stack is not None and not physical.get("perfect_conductor"):
                _required(
                    app.assign_coating(
                        name,
                        conductivity=physical["conductivity_s_m"],
                        use_thickness=True,
                        thickness=f"{physical['thickness_m']:.16g}m",
                        is_two_side=True,
                        is_shell_element=True,
                        name=f"film_{name}",
                    ),
                    f"assign finite conductivity film {name}",
                )
            else:
                pec.append(name)
        else:
            _required(
                model.sweep_along_vector(name, _mm((0, 0, physical["thickness_m"]))),
                f"extrude {name}",
            )
            material = (
                conductor_material(physical["conductivity_s_m"])
                if physical["conductivity_s_m"]
                else "pec"
            )
            _required(app.assign_material(name, material), f"assign metal {name}")
            if hfss:
                model[name].solve_inside = True
            solids.append(name)

    nets = defaultdict(list)
    for sheet, net in scene.conductor_nets.items():
        nets[net].append(sheet)
    links = []
    for i, link in enumerate(scene.links, 1):
        name = f"link_{i}"
        mat = conductor_material(link.conductivity_s_m)
        if link.kind == "airbridge":
            _airbridge(model, link, name, mat)
        else:
            _required(
                model.create_polyline(
                    [_mm(p) for p in link.points_m],
                    name=name,
                    material=mat,
                    xsection_type="Circle",
                    xsection_width=link.width_m * 1000,
                    xsection_bend_type="Curved",
                ),
                f"create wirebond {link.name}",
            )
        _cut(model, name, [s for s in dict.fromkeys(scene.link_contacts[link.name]) if s in solids])
        links.append(name)
        nets[scene.conductor_nets[scene.link_contacts[link.name][0]]].append(name)
    if hfss:
        _cut(model, "air", solids + links)
        if pec:
            _required(app.assign_perfecte_to_sheets(pec, name="metal"), "assign conductor PEC")
    _required(
        app.mesh.assign_length_mesh(
            list(scene.conductors) + links,
            inside_selection=False,
            maximum_length=study.max_element_m * 1000,
            maximum_elements=None,
            name="metal_length",
        ),
        "assign conductor mesh",
    )
    if study.kind == "capacitance":
        for name, polygon in scene.conductors.items():
            if name in scene.grounds:
                continue
            gaps = [
                polygon.distance(other)
                for other_name, other in scene.conductors.items()
                if scene.conductor_nets[other_name] != scene.conductor_nets[name]
                and abs(scene.conductor_z[name] - scene.conductor_z[other_name]) < 1e-12
            ]
            # Isolated strips and stacked plates also concentrate charge at their edges.
            width = 2 * polygon.area / polygon.length
            size = min(study.max_element_m, width / 4, min(gaps, default=width) / 3)
            if size < study.max_element_m:
                _required(
                    app.mesh.assign_length_mesh(
                        [name],
                        inside_selection=False,
                        maximum_length=size * 1000,
                        maximum_elements=None,
                        name=f"signal_length_{name}",
                    ),
                    f"refine signal {name}",
                )
    # Native solids cannot occupy dielectric volume in Q3D or HFSS.
    for domain in volumes:
        _cut(model, domain, solids + links)
    return nets
