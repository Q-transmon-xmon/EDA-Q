"""Native Metal flip-chip assembly with ordered, single-layer carrier fanout.

This layout strategy uses SQUID Pocket6 and PocketTeeth qubits,
fixed interdigital couplers and ReadoutResFC resonators. Unsupported devices
fail at profile selection; Metal's catalog is not a universal routing contract.
All dimensions below are metres. Process/EM qualification is separate.
"""

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

from shapely.geometry import Point

from edaq.devices.metal_component import import_metal_component
from edaq.devices.metal_profiles import SQUID_POCKET_MODELS, pocket_targets, squid_pocket
from edaq.electromagnetics import EMService, build_em_request, qualify_em
from edaq.interfaces.analysis import BackendUnavailable, CalculationService
from edaq.layout.metal_ground import plan_ground_contacts
from edaq.layout.metal_prototype import MetalGridPrototype, _pins, build_metal_grid_prototype
from edaq.layout.metal_validation import verify_assembly
from edaq.layout.perimeter import plan_perimeter_fanout
from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal.catalog import plain
from edaq.pdk.metal.export import write_review_geometry
from edaq.pdk.qualification import qualify_process


@dataclass
class MetalAssembly:
    prototype: MetalGridPrototype
    routes: list[dict]
    package_ports: list[dict]
    field_targets: list[dict]
    controls: list[dict]

    @property
    def design(self):
        return self.prototype.design

    def verify(self):
        report = verify_assembly(
            self.design, self.prototype.rows, self.routes, self.package_ports, self.field_targets
        )
        report.update(
            scope="Native Metal SQUID pocket / fixed-capacitor flip-chip assembly",
            qubit_profiles=dict(self.prototype.profiles),
            qubits=len(self.prototype.graph.nodes),
            topology_edges=len(self.prototype.graph.edges),
            resonators=len(self.prototype.projections),
            drive_lines=sum(c["role"] == "drive" for c in self.controls),
            flux_lines=sum(c["role"] == "qubit_flux" for c in self.controls),
            feedlines=len({p["row"] for p in self.package_ports if p["role"] == "feedline"}),
            package_ports=len(self.package_ports),
            package_side_counts=self.design.metadata.get("package_fanout", {}).get(
                "side_counts", {}
            ),
            cpw_routes=len(self.routes),
            native_junctions_are_simulation_only=True,
            fabrication_released=False,
        )
        return report

    def write(
        self,
        output,
        *,
        evidence=None,
        service=None,
        mesh_policy=None,
        progress=None,
        study=None,
        backend=None,
    ):
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        (output / "verification.json").write_text(
            json.dumps(
                {
                    "status": "verification_in_progress",
                    "geometry_passed": False,
                    "fabrication_released": False,
                }
            ),
            encoding="utf-8",
        )
        progress = progress or (lambda _: None)
        progress("Checking conductors, interfaces, ground and contact reservations")
        report = self.verify()
        progress("Building process and EM qualification records")
        process = qualify_process(self.design, evidence, geometry_passed=report["geometry_passed"])
        request = build_em_request(
            self.design,
            self.package_ports,
            evidence=evidence,
            mesh_policy=mesh_policy,
            study=study,
            backend=backend,
        )
        service = service or CalculationService()
        em = {
            "status": "inputs_incomplete",
            "request_id": request.identity,
            "missing_process_evidence": process["missing_evidence"],
            "solved": False,
        }
        if not isinstance(service, EMService) and request.operation not in service.capabilities():
            try:
                service.evaluate(request)
            except BackendUnavailable as exc:
                em.update(status="backend_unavailable", reason=str(exc))
        elif report["geometry_passed"]:
            try:
                result = qualify_em(
                    self.design,
                    self.package_ports,
                    service=service,
                    evidence=evidence,
                    mesh_policy=mesh_policy,
                    study=study,
                    backend=backend,
                )
            except BackendUnavailable as exc:
                em.update(status="backend_unavailable", reason=str(exc))
            except ValueError as exc:
                em.update(status="inputs_incomplete", reason=str(exc))
            else:
                em.update(status="solver_result", solved=True, result=asdict(result))
        report["process_status"] = process["status"]
        report["em_status"] = em["status"]
        report["readback"] = []
        report["provenance"] = self.design.pdk.provenance()
        if report["geometry_passed"]:
            native_rows = [r for group in self.prototype.rows.values() for r in group]
            for ext in ("gds", "oas"):
                progress(f"Exporting {ext.upper()} and checking integer-grid readback")
                report["readback"].append(
                    write_review_geometry(native_rows, output / f"layout.{ext}")
                )
        else:
            for name in ("layout.gds", "layout.oas", "preview.png"):
                (output / name).unlink(missing_ok=True)
        self.prototype.graph.save(output / "topology.json")
        progress("Saving revision-bound connectivity and qualification evidence")
        documents = {
            "verification": report,
            "controls": self.controls,
            "ground_contact_plan": self.design.metadata["ground_contact_plan"],
            "routes": self.routes,
            "package_ports": self.package_ports,
            "field_targets": self.field_targets,
            "process_qualification": process,
            "em_qualification": em,
            "em_input": {**asdict(request), "request_id": request.identity},
            "connectivity": {
                "nets": {n: asdict(v) for n, v in self.design.connectivity.nets.items()},
                "field_links": {
                    n: asdict(v) for n, v in self.design.connectivity.field_links.items()
                },
            },
        }
        for name, payload in documents.items():
            (output / f"{name}.json").write_text(
                json.dumps(plain(payload), indent=2), encoding="utf-8"
            )
        if not report["geometry_passed"]:
            raise ValueError(f"Metal assembly geometry failed: {report['errors'][:8]}")
        return report

    def preview(self, path):
        qubits = len(self.prototype.graph.nodes)
        self.prototype.preview(
            path,
            title=f"Metal {qubits} qubits / SQUID pocket / fixed coupling | geometry review",
            carrier_title=f"Carrier: readout / drive / flux / {len(self.package_ports)} package ports",
        )


def build_metal_q36(
    graph=None,
    *,
    provider=None,
    pitch=4e-3,
    profiles=("TransmonPocket6",),
    coupler_options=None,
    package_layout="four_sides",
    pad_pitch=210e-6,
):
    """Build from a cardinal grid topology, including sparse edges and holes.

    Internal ordered channels escape into an exterior collar. By default native
    launchpads are distributed equally across four sides, with PDK-radius corner
    tracks. ``two_sides`` preserves the original row-bank package arrangement.
    Select TransmonPocket6 or TransmonPocketTeeth per node with a mapping, or
    cycle over a sequence. Both use the native two-junction SQUID composition.
    """
    if package_layout not in {"four_sides", "two_sides"}:
        raise ValueError("Unknown package_layout; choose four_sides or two_sides")
    if not math.isfinite(pad_pitch) or pad_pitch < 210e-6:
        raise ValueError("Native launchpad pad_pitch must be finite and >= 210 um")
    if pitch < 3.6e-3:
        raise ValueError(
            "Metal full fanout requires pitch >= 3.6 mm for native resonator/package envelopes"
        )
    provider = provider or MetalProvider()
    # The native profile has 10/6 um pins. Other cross-sections need an explicit
    # taper/profile adapter; do not stretch pins or invent process layers.
    for role in ("drive", "qubit_flux", "feedline", "resonator"):
        section = provider.technology.profile(role)
        if abs(section.width - 10e-6) > 1e-12 or abs(section.gap - 6e-6) > 1e-12:
            raise ValueError(
                f"{role}: full Metal profile requires 10/6 um; a native taper adapter is required"
            )
    if provider.technology.layers["base_metal"].layer != 1:
        raise ValueError(
            "Full Metal profile needs an explicit native layer mapping for base_metal != 1"
        )
    radius = max(
        provider.technology.profile(r).radius
        for r in ("drive", "qubit_flux", "feedline", "resonator")
    )
    lane_pitch = (
        pad_pitch
        if package_layout == "two_sides"
        else max(150e-6, 2 * radius + 22e-6 + provider.technology.rules.min_space)
    )
    if radius > 100e-6:
        raise ValueError(
            "Native Metal fanout supports bend radius <= 100 um; enlarge the access profile"
        )
    selected = profiles.values() if isinstance(profiles, dict) else profiles
    if unsupported := set(selected) - set(SQUID_POCKET_MODELS):
        raise ValueError(f"No full SQUID control profile for {sorted(unsupported)}")
    p = build_metal_grid_prototype(
        graph,
        provider=provider,
        pitch=pitch,
        profiles=profiles,
        coupler_options=coupler_options,
        qubit_adapter=squid_pocket,
        resonator_options={"readout_cpw_width": "10um", "readout_cpw_gap": "6um"},
        route_radius=radius,
    )
    p.design.name = "metal_q36_full"
    routes = list(p.routes)
    ports, controls, targets = (
        [],
        [],
        [
            {"source": a, "target": b, "position": xy, "mechanism": "capacitive_projection"}
            for a, b, xy in p.projections
        ],
    )
    new_names, mapped_chips = [], {}

    def create(identifier, name, options):
        if name in p.cells:
            raise ValueError(f"Generated assembly name collision: {name}")
        p.cells[name] = p.session.create(
            identifier, name=name, options={**options, "chip": "carrier"}
        )
        new_names.append(name)
        mapped_chips[name] = "carrier"
        return p.cells[name]

    def launch(name, x, y, left, role, row):
        cell = create(
            "metal.terminations.LaunchpadWirebond",
            name,
            {
                "pos_x": f"{x - (25e-6 if left else -25e-6)}m",
                "pos_y": f"{y}m",
                "orientation": 0 if left else 180,
            },
        )
        tie = _pins(cell)["tie"]
        ports.append(
            {
                "name": name,
                "component": name,
                "terminal": "tie",
                "chip": "carrier",
                "position": tie["position"],
                "direction": tie["direction"],
                "width_m": tie["width"],
                "gap_m": tie["gap"],
                "role": role,
                "side": "left" if left else "right",
                "row": row,
                "impedance_ohm": 50,
                "impedance_status": "requested_not_calibrated",
            }
        )
        return (name, "tie")

    def route(name, points, endpoints, *, termination=None):
        points = [
            tuple(pt)
            for i, pt in enumerate(points)
            if i == 0 or math.dist(pt, points[i - 1]) > 1e-12
        ]
        for i in range(1, len(points) - 1):
            if (
                min(math.dist(points[i - 1], points[i]), math.dist(points[i], points[i + 1]))
                < 2 * radius
            ):
                raise ValueError(f"{name}: insufficient lead for PDK bend radius")
        cell = create(
            "metal.tlines.PolylineCPW",
            name,
            {
                "points": [[x / p.session.scale, y / p.session.scale] for x, y in points],
                "trace_width": "10um",
                "trace_gap": "6um",
                "fillet": f"{radius}m",
            },
        )
        record = {
            "name": name,
            "endpoints": endpoints,
            "chip": "carrier",
            "points_m": points,
            "radius_m": radius,
            "width_m": 10e-6,
            "gap_m": 6e-6,
        }
        if termination:
            record["termination"] = termination
        routes.append(record)
        return cell

    placements = p.design.metadata["placement"]
    row_values = sorted({y for _, y in p.graph.positions.values()})
    package_x = p.design.chips["carrier"]["size"][0] / 2 - 0.75e-3
    net_plans, field_plans = [], []
    for row, logical_y in enumerate(row_values):
        nodes = sorted(
            (n for n in p.graph.nodes if p.graph.positions[n][1] == logical_y),
            key=lambda n: placements[n][0],
        )
        y = placements[nodes[0]][1]
        banks = (nodes[: (len(nodes) + 1) // 2], nodes[(len(nodes) + 1) // 2 :])
        for bank, names in enumerate(banks):
            left = bank == 0
            access = [
                (n, role, spec) for n in names for role, spec in pocket_targets(p.cells[n]).items()
            ]
            access.sort(key=lambda t: t[2]["position"][0], reverse=not left)
            if len(access) * lane_pitch + 1.2e-3 > pitch:
                raise ValueError(
                    "Too many controls per row bank for this pitch; increase pitch or change package strategy"
                )
            for lane, (node, role, spec) in enumerate(access):
                name = ("D_" if role == "drive" else "F_") + node
                xy = spec["position"]
                track_y = y - 0.95e-3 - lane * lane_pitch
                pad = launch(
                    "P_" + name,
                    -package_x if left else package_x,
                    track_y,
                    left,
                    "drive" if role == "drive" else "qubit_flux",
                    row,
                )
                start = _pins(p.cells[pad[0]])[pad[1]]["position"]
                cell = route(
                    name,
                    [start, (xy[0], track_y), xy],
                    (pad, None),
                    termination="open" if role == "drive" else "grounded",
                )
                if role == "drive":
                    # A real capacitive patch and a surrounding open etch cap.
                    native_xy = (xy[0] / p.session.scale, xy[1] / p.session.scale)
                    cell.component.add_qgeometry(
                        "poly",
                        {"drive_patch": Point(native_xy).buffer(20e-6 / p.session.scale)},
                        layer=1,
                        chip="carrier",
                    )
                    cell.component.add_qgeometry(
                        "poly",
                        {"drive_patch_clearance": Point(native_xy).buffer(26e-6 / p.session.scale)},
                        layer=1,
                        chip="carrier",
                        subtract=True,
                    )
                net_plans.append(
                    (
                        name,
                        "drive" if role == "drive" else "qubit_flux",
                        [pad, (name, "start"), (name, "end")],
                    )
                )
                targets.append({"source": node, "target": name, **spec})
                field_plans.append((name, node, spec))
                controls.append(
                    {
                        "component": name,
                        "qubit": node,
                        "role": "drive" if role == "drive" else "qubit_flux",
                        "bank": "left" if left else "right",
                        "lane": lane,
                        "row": row,
                        "target_m": xy,
                        "termination": "open" if role == "drive" else "grounded",
                    }
                )

        # A native tee has two DC conductors. Secondary feeds the resonator;
        # primary belongs to the continuous row feedline, with a field link.
        tees = []
        for node in nodes:
            xq, _ = placements[node]
            tee = "T_" + node
            create(
                "metal.couplers.CoupledLineTee",
                tee,
                {"pos_x": f"{xq + 1.05e-3}m", "pos_y": f"{y + 1.2e-3}m"},
            )
            tees.append(tee)
            r = "R_" + node
            a, b = _pins(p.cells[r])["readout"], _pins(p.cells[tee])["second_end"]
            name = "RO_" + node
            route(
                name,
                [a["position"], (b["position"][0], a["position"][1]), b["position"]],
                ((r, "readout"), (tee, "second_end")),
            )
            net_plans.append(
                (
                    name,
                    "readout",
                    [(r, "readout"), (name, "start"), (name, "end"), (tee, "second_end")],
                )
            )
        start = launch(f"P_FL{row}_L", -package_x, y + 1.2e-3, True, "feedline", row)
        finish = launch(f"P_FL{row}_R", package_x, y + 1.2e-3, False, "feedline", row)
        links = [(start, (tees[0], "prime_start"))]
        links.extend(
            ((a, "prime_end"), (b, "prime_start")) for a, b in zip(tees, tees[1:], strict=False)
        )
        links.append(((tees[-1], "prime_end"), finish))
        endpoints = [start, finish]
        for i, (a, b) in enumerate(links):
            name = f"FL{row}_{i}"
            route(
                name,
                [_pins(p.cells[a[0]])[a[1]]["position"], _pins(p.cells[b[0]])[b[1]]["position"]],
                (a, b),
            )
            endpoints.extend([a, (name, "start"), (name, "end"), b])
        net_plans.append((f"FL{row}", "feedline", list(dict.fromkeys(endpoints))))

    if package_layout == "four_sides":
        fanout = plan_perimeter_fanout(
            [
                {
                    "name": port["name"],
                    "position": port["position"],
                    "side": port["side"],
                    "width": port["width_m"],
                    "gap": port["gap_m"],
                    "radius": radius,
                }
                for port in ports
            ],
            pad_pitch=pad_pitch,
            min_space=provider.technology.rules.min_space,
            minimum_die_size=p.design.chips["carrier"]["size"],
        )
        for port in ports:
            spec = fanout["ports"][port["name"]]
            angle = math.radians(spec["direction"])
            x, y = spec["position"]
            pad_cell = p.cells[port["name"]].component
            pad_cell.options.update(
                pos_x=f"{x - 25e-6 * math.cos(angle)}m",
                pos_y=f"{y - 25e-6 * math.sin(angle)}m",
                orientation=spec["direction"],
            )
            pad_cell.rebuild()
            port.update(
                position=_pins(p.cells[port["name"]])["tie"]["position"],
                direction=spec["direction"],
                side=spec["side"],
                escape_side=spec["escape_side"],
                escape_position=spec["escape_position"],
            )
        # Change only the package end of each line. Readout taps, field targets,
        # flux grounding and the original circuit nets retain their identities.
        for record in routes:
            points = list(record["points_m"])
            changed = False
            for end, endpoint in enumerate(record["endpoints"]):
                if endpoint is None or endpoint[0] not in fanout["ports"]:
                    continue
                extra = fanout["ports"][endpoint[0]]["points_m"]
                points = list(reversed(extra)) + points[1:] if end == 0 else points[:-1] + extra
                changed = True
            if not changed:
                continue
            record["points_m"] = points
            cell = p.cells[record["name"]].component
            # Preserve the real drive patch and its open etch cap across rebuild.
            frame = p.session.design.qgeometry.tables["poly"]
            patches = frame[
                (frame.component == cell.id) & frame.name.str.startswith("drive_patch")
            ].copy()
            cell.options.points = [[x / p.session.scale, y / p.session.scale] for x, y in points]
            cell.rebuild()
            for patch in patches.itertuples():
                cell.add_qgeometry(
                    "poly",
                    {patch.name: patch.geometry},
                    layer=1,
                    chip="carrier",
                    subtract=bool(patch.subtract),
                )
        old_size = p.design.chips["carrier"]["size"]
        p.design.chips["carrier"]["size"] = tuple(
            max(a, b) for a, b in zip(old_size, fanout["required_size_m"], strict=False)
        )
        p.design.metadata["package_fanout"] = fanout
        for control in controls:
            control["escape_bank"] = control["bank"]
            control["bank"] = fanout["ports"]["P_" + control["component"]]["side"]
    else:
        p.design.metadata["package_fanout"] = {
            "layout": "two_sides",
            "side_counts": {
                side: sum(port["side"] == side for port in ports) for side in ("left", "right")
            },
        }
    p.design.metadata["control_lane_pitch_m"] = lane_pitch
    for name in new_names:
        chip = mapped_chips[name]
        p.rows[name] = [{**r, "chip": chip} for r in p.cells[name].geometry()]
        imported = import_metal_component(p.design, p.cells[name], name=name, chip=chip)
        imported.metadata["assembly_chip_assignment"] = {
            "native_option": p.cells[name].component.options.chip,
            "mapped_chip": chip,
            "reason": "explicit carrier assembly; some upstream components omit chip in make()",
        }
    for name, role, endpoints in net_plans:
        p.design.add_net(name, role, endpoints, chip="carrier")
    for name, node, spec in field_plans:
        for component in (name, node):
            p.design.get_component(component).add_terminal(
                "control_projection_" + name,
                spec["position"],
                0,
                interface=spec["mechanism"],
                role="drive" if name.startswith("D_") else "qubit_flux",
                unused="required",
            )
        p.design.connectivity.add_field_link(
            "FIELD_" + name,
            (node, "control_projection_" + name),
            (name, "control_projection_" + name),
            kind=spec["mechanism"],
            metadata={"calibrated": False},
        )
    for name in new_names:
        if name.startswith("T_"):
            p.design.connectivity.add_field_link(
                "INTERNAL_" + name,
                (name, "prime_start"),
                (name, "second_end"),
                kind="planar_capacitive",
                metadata={"internal_device_relation": True, "calibrated": False},
            )
    p.design.metadata["qualification"] = "metal_full_geometry_review"
    p.design.metadata["package_ports"] = ports
    p.design.metadata["control_plan"] = controls
    p.design.metadata["ground_contact_plan"] = plan_ground_contacts(p.design, p.rows)
    return MetalAssembly(p, routes, ports, targets, controls)
