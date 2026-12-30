"""Independent integer-grid conductor, endpoint and package checks."""

import math

import klayout.db as kdb
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from edaq.layout.metal_ground import ground_regions, verify_ground_contacts
from edaq.layout.metal_prototype import _parts
from edaq.pdk.qfoundry import to_region


def verify_assembly(design, rows, route_records, package_ports, field_targets):
    errors: list[str] = []
    shapes: list[Polygon] = []
    owners: list[str] = []
    chips: list[str] = []
    parts: dict[str, list[int]] = {}
    frame = design.geometry.polygons
    if set(frame.component_name) != set(rows):
        errors.append("geometry component set changed; regenerate the assembly")
    for name, group in rows.items():
        imported = list(frame[frame.component_name == name].itertuples())
        if len(imported) != len(group) or any(
            actual.geometry.wkb != row["geometry"].wkb
            or bool(actual.subtract) != row["subtract"]
            or bool(actual.helper) != row["helper"]
            or actual.chip != row["chip"]
            for actual, row in zip(imported, group, strict=False)
        ):
            errors.append(f"{name}: geometry snapshot changed")
        parts[name] = []
        for polygon in _parts(group):
            parts[name].append(len(shapes))
            shapes.append(polygon)
            owners.append(name)
            chips.append(group[0]["chip"])
    parent = list(range(len(shapes)))
    net_members = {}
    memberships: dict[int, str] = {}

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def endpoint_part(component, terminal):
        point = Point(terminal.position)
        hits = [i for i in parts[component] if shapes[i].distance(point) <= 2e-9]
        if len(hits) != 1:
            errors.append(f"{component}.{terminal.name}: {len(hits)} physical conductor matches")
            return None
        return hits[0]

    for net in design.connectivity.nets.values():
        matched = []
        for endpoint in net.endpoints:
            terminal = design.get_component(endpoint.component).get_terminal(endpoint.terminal)
            index = endpoint_part(endpoint.component, terminal)
            if index is not None:
                matched.append(index)
        matched = list(dict.fromkeys(matched))
        net_members[net.name] = matched
        for index in matched:
            if index in memberships and memberships[index] != net.name:
                errors.append(f"{owners[index]}: conductor belongs to two different DC nets")
            memberships[index] = net.name
        if matched:
            for index in matched[1:]:
                parent[find(index)] = find(matched[0])

    checks = 0
    for record in route_records:
        name = record["name"]
        if len(parts[name]) != 1:
            errors.append(f"{name}: route conductor is disconnected")
            continue
        for pin, endpoint in zip(("start", "end"), record["endpoints"], strict=True):
            if endpoint is None:
                continue
            a = design.get_component(name).get_terminal(pin)
            b = design.get_component(endpoint[0]).get_terminal(endpoint[1])
            if math.dist(a.position, b.position) > 2e-9:
                errors.append(f"{name}.{pin}: endpoint position mismatch")
            if abs((a.direction - b.direction) % 360 - 180) > 1e-5:
                errors.append(f"{name}.{pin}: endpoint normal mismatch")
            if abs(a.width - b.width) > 1e-9 or abs(a.gap - b.gap) > 1e-9:
                errors.append(f"{name}.{pin}: cross-section mismatch; taper required")
            index = endpoint_part(endpoint[0], b)
            if index is not None and shapes[index].distance(shapes[parts[name][0]]) > 2e-9:
                errors.append(f"{name}.{pin}: open conductor joint")
            checks += 1

    spacing = design.pdk.technology.rules.min_space
    tree = STRtree(shapes)
    pairs = 0
    for i, shape in enumerate(shapes):
        x0, y0, x1, y1 = shape.bounds
        for candidate in tree.query(box(x0 - spacing, y0 - spacing, x1 + spacing, y1 + spacing)):
            j = int(candidate)
            if j <= i or chips[i] != chips[j] or find(i) == find(j):
                continue
            pairs += 1
            distance = shape.distance(shapes[j])
            if distance < spacing - 2e-9:
                errors.append(
                    f"unintended conductor proximity: {owners[i]}/{owners[j]} ({distance:.9g} m)"
                )

    # An intended net does not prove a physical connection. Walk only real
    # metal contacts, independently of the intended-net union used above.
    for name, members in net_members.items():
        pending = set(members)
        reached = {pending.pop()} if pending else set()
        while pending:
            adjacent = {
                i for i in pending if any(shapes[i].distance(shapes[j]) <= 2e-9 for j in reached)
            }
            if not adjacent:
                errors.append(f"{name}: physically disconnected DC net")
                break
            reached.update(adjacent)
            pending.difference_update(adjacent)

    for target in field_targets:
        if target["mechanism"] == "capacitive_projection":
            for component in (target["source"], target["target"]):
                if not any(shapes[i].covers(Point(target["position"])) for i in parts[component]):
                    errors.append(f"{component}: coupling projection misses physical metal")
        elif target["mechanism"] == "inductive_projection":
            source = target["source"]
            # Close only the two explicitly modelled JJ gaps to inspect the
            # SQUID aperture. JJ helpers remain excluded from exported masks.
            helpers = [r["geometry"] for r in rows[source] if r.get("simulation_junction")]
            closed = unary_union([shapes[i] for i in parts[source]] + helpers).buffer(2e-9)
            polygons = [closed] if closed.geom_type == "Polygon" else list(closed.geoms)
            holes = [Polygon(ring) for poly in polygons for ring in poly.interiors]
            point = Point(target["position"])
            if len(helpers) != 2 or not any(hole.covers(point) for hole in holes):
                errors.append(f"{source}: flux projection misses a two-junction SQUID aperture")
            if not any(shapes[i].distance(point) <= 2e-9 for i in parts[target["target"]]):
                errors.append(f"{target['target']}: flux control does not reach its target")
    errors.extend(design.connectivity.validate())

    # Reconstruct ground and check each open/short termination against actual
    # conductor geometry.  A declaration in terminal metadata is insufficient.
    ground, boundaries, signals = ground_regions(design, rows)
    ground_report = {}
    for chip in design.chips:
        pieces = list(ground[chip].each())
        ground_report[chip] = {
            "regions": len(pieces),
            "area_m2": ground[chip].area() * 1e-18,
            "return_network_status": "requires_bonding_and_ground_return_qualification",
        }
    contact_report = verify_ground_contacts(
        design, rows, design.metadata["ground_contact_plan"], grounds=ground, signals=signals
    )
    errors.extend(contact_report["errors"])
    grounded = 0
    permitted_shorts = {}
    for record in route_records:
        if "termination" not in record:
            continue
        signal = kdb.Region()
        for row in rows[record["name"]]:
            if not row["subtract"] and not row["helper"]:
                signal += to_region(row["geometry"])
        actual = signal.merged().interacting(ground[record["chip"]])
        contact = not actual.is_empty()
        expected = record["termination"] == "grounded"
        grounded += int(contact)
        if expected:
            end = design.get_component(record["name"]).get_terminal("end").position
            permitted_shorts[record["name"]] = to_region(Point(end).buffer(20e-6))
        if contact != expected:
            errors.append(f"{record['name']}: physical {record['termination']} termination failed")

    width_checks = 0
    for name, group in rows.items():
        chip = group[0]["chip"]
        signal = kdb.Region()
        for r in group:
            if r["geometry"].area and not r["helper"]:
                if r["layer"] != design.pdk.technology.layers["base_metal"].layer:
                    errors.append(f"{name}: illegal/unmapped physical layer {r['layer']}")
                if not (to_region(r["geometry"]) - boundaries[chip]).is_empty():
                    errors.append(f"{name}: geometry outside {chip} die boundary")
                if not r["subtract"]:
                    signal += to_region(r["geometry"])
        signal.merge()
        if not signal.width_check(
            round(design.pdk.technology.rules.min_width / 1e-9) - 2
        ).is_empty():
            errors.append(f"{name}: conductor violates minimum width")
        width_checks += 1
        allowed = permitted_shorts.get(name, kdb.Region())
        if not (signal - allowed).interacting(ground[chip]).is_empty():
            errors.append(f"{name}: unintended physical signal-to-ground contact")

    for record in route_records:
        points = record.get("points_m")
        if points and not LineString(points).is_simple:
            errors.append(f"{record['name']}: self-intersecting CPW centreline")
    if len({p["name"] for p in package_ports}) != len(package_ports):
        errors.append("duplicate package port names")
    registered_ports = {p["component"] for p in package_ports}
    native_pads = {
        n
        for n, c in design.components.items()
        if getattr(c, "element", "") == "metal.terminations.LaunchpadWirebond"
    }
    if registered_ports != native_pads:
        errors.append("package manifest differs from native launchpad set")
    for port in package_ports:
        terminal = design.get_component(port["component"]).get_terminal("tie")
        if math.dist(terminal.position, port["position"]) > 2e-9:
            errors.append(f"{port['name']}: package pin moved")
        if abs((terminal.direction - port["direction"] + 180) % 360 - 180) > 1e-5:
            errors.append(f"{port['name']}: package pin normal changed")
        fanout = design.metadata.get("package_fanout", {})
        spec = fanout.get("ports", {}).get(port["name"])
        if spec and (
            port.get("side") != spec["side"]
            or math.dist(terminal.position, spec["position"]) > 2e-9
            or abs((terminal.direction - spec["direction"] + 180) % 360 - 180) > 1e-5
        ):
            errors.append(f"{port['name']}: package perimeter assignment changed")
        if not any(
            any(e.component == port["component"] for e in net.endpoints)
            for net in design.connectivity.nets.values()
        ):
            errors.append(f"{port['name']}: unconnected package pad")
    return {
        "errors": errors,
        "geometry_passed": not errors,
        "endpoint_checks": checks,
        "nearby_conductor_pairs_checked": pairs,
        "physical_grounded_terminations": grounded,
        "physical_layers": sorted({row["layer"] for group in rows.values() for row in group}),
        "independent_conductor_groups": len({find(i) for i in range(len(shapes))}),
        "minimum_width_components_checked": width_checks,
        "physical_dc_nets_checked": len(net_members),
        "minimum_space_m": spacing,
        "ground_geometry": ground_report,
        "ground_contact_plan": contact_report,
        "qualification_limits": [
            "Ground connectivity across dies and package requires a physical bonding/return model",
            "Geometry does not calibrate impedance, frequency, flux mutual inductance or crosstalk",
            "Native junction helper sheets are not fabrication junction masks",
        ],
    }
