# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Build all carrier signals together in ordered, disjoint routing bands."""

from __future__ import annotations

import math

import klayout.db as kdb

from edaq.elements.qf36_geometry import rounded_path as rounded_points
from edaq.pdk.qfoundry import DBU, box, cpw_parameters
from edaq.qf36 import half_wave_length_um as half_wave_length
from edaq.topology import generate_topology

from .devices import Device, device
from .model import Net, Parameters, Study


def floor(size: float) -> kdb.Region:
    """Return a square die centered at the assembly origin."""
    return box(-size / 2, -size / 2, size / 2, size / 2)


def length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))


def launcher(
    x: float, y: float, width: float = 15.5, gap: float = 7.0
) -> tuple[kdb.Region, kdb.Region]:
    """Return a 300 by 100 pad with a 200 micrometer taper.

    Returns:
        Pad metal and etch envelope. Pad pitch is measured along the edge.
    """
    side = 1 if x > 0 else -1

    def outline(profile):
        boundary = [(u, v) for u, v in profile] + [(u, -v) for u, v in reversed(profile)]
        vertices = [kdb.DPoint(x - side * u, y + v) for u, v in boundary]
        region = kdb.Region(kdb.DPolygon(vertices).to_itype(DBU))
        return region.round_corners(3000, 3000, 48)

    metal = outline([(-150, 50), (140, 50), (335, width / 2), (350, width / 2)])
    outer = outline([(-180, 80), (140, 80), (335, width / 2 + gap), (350, width / 2 + gap)])
    return metal, outer


def make_net(
    name: str,
    role: str,
    points: list[tuple[float, float]],
    ports: list[tuple[float, float]],
    target: str,
    radius: float = 50.0,
    core_width: float | None = None,
) -> Net:
    """Construct a complete physical signal, including its pads and terminal.

    Returns:
        A net on the single carrier base-metal layer.
    """
    flux = role in {"qubit_flux", "coupler_flux"}
    dims = cpw_parameters()[
        "flux_line" if flux else "resonator" if role == "resonator" else "feedline"
    ]
    if core_width is not None:
        dims = {**dims, "width": core_width}
    sampled = rounded_points(points, radius)
    vertices = [kdb.DPoint(*point) for point in sampled]
    width, gap = dims["width"], dims["gap"]
    core = kdb.Region(kdb.DPath(vertices, width, 0, 0).polygon().to_itype(DBU))
    envelope = kdb.Region(
        kdb.DPath(vertices, width + 2 * gap, gap, 0 if flux else gap).polygon().to_itype(DBU)
    )
    for port in ports:
        metal, outer = launcher(*port, dims["width"], dims["gap"])
        core += metal
        envelope += outer
    if flux:
        x, y = points[-1]
        core += box(x - dims["width"] / 2, y - 1, x + dims["width"] / 2, y + 6)
    elif role in {"drive", "resonator"}:
        x, y = points[0] if role == "resonator" else points[-1]
        terminal = box(x - 15, y - 15, x + 15, y + 15)
        core += terminal
        envelope += terminal.sized(7000)
    return Net(
        name,
        role,
        core.merged(),
        envelope.merged(),
        sampled,
        ports,
        target,
        radius,
        length(sampled),
        None,
        "base_metal",
    )


def resonator_points(
    x: float, y: float, span: float, inlet: float = 160.0
) -> list[tuple[float, float]]:
    """Return a half-wave resonator in the reserved row readout band."""
    left, right = x - span / 2, x + span / 2
    points = [(x - 130, y + inlet), (left, y + inlet), (left, y + 250)]
    for index in range(8):
        endpoint = right if index % 2 == 0 else left
        points.append((endpoint, y + 250 + 102 * index))
        if index < 7:
            points.append((endpoint, y + 352 + 102 * index))
    points.extend([(left, y + 1064.5), (left + 250, y + 1064.5)])
    return points


def add_controls(
    nets: list[Net],
    targets: list[tuple[float, float, str, str, str]],
    row_y: float,
    side: int,
    p: Parameters,
    *,
    vertical_band: bool = False,
) -> None:
    """Route ordered targets from one edge without permuting their order."""
    targets = sorted(targets, key=lambda item: -side * item[0])
    for index, (tx, ty, name, role, target) in enumerate(targets):
        lane_y = row_y - (200 if vertical_band else 350) - index * p.lane_pitch
        pad_y = row_y + (500 if vertical_band else 800) - index * p.pad_pitch
        pad = (side * p.pad_x, pad_y)
        points = [
            (side * (p.pad_x - 340), pad_y),
            (side * 10750, pad_y),
            (side * 9000, lane_y),
            (tx, lane_y),
            (tx, ty),
        ]
        nets.append(make_net(name, role, points, [pad], target))


def place_devices(p: Parameters) -> list[Device]:
    """Place 36 qubits and one independent oscillator on each of 60 edges.

    Returns:
        Device records with explicit qubit neighbor identities.
    """
    devices = []
    graph = generate_topology("grid", rows=6, columns=6)
    sites = {tuple(pos): node for node, pos in graph.positions.items()}
    edges = {frozenset(edge) for edge in graph.edges}
    for (column, row), name in sorted(sites.items(), key=lambda item: item[0][::-1]):
        x, y = (column - 2.5) * p.pitch, (row - 2.5) * p.pitch
        devices.append(
            device(
                name,
                "qubit",
                x,
                y,
                island_width=p.qubit_island_width,
                island_height=p.height(row, column),
                junction_width=p.junction_width(row, column),
            )
        )
        if frozenset((name, sites.get((column + 1, row)))) in edges:
            devices.append(
                device(
                    f"CH{row}{column}",
                    "coupler",
                    x + p.pitch / 2,
                    y,
                    (name, sites[column + 1, row]),
                    "horizontal",
                    p.pitch,
                    qubit_width=p.qubit_island_width,
                    qubit_height=p.qubit_island_height,
                    island_width=p.coupler_island_width,
                    island_height=p.coupler_island_height,
                    junction_width=p.coupler_junction_width,
                    arm_width=p.coupler_arm_width,
                    arm_y=p.coupler_arm_y,
                    tip_height=p.coupler_horizontal_tip_height,
                    tip_depth=p.coupler_tip_depth,
                    coupling_gap=p.coupling_gap,
                )
            )
        if frozenset((name, sites.get((column, row + 1)))) in edges:
            devices.append(
                device(
                    f"CV{row}{column}",
                    "coupler",
                    x,
                    y + p.pitch / 2,
                    (name, sites[column, row + 1]),
                    "vertical",
                    p.pitch,
                    qubit_width=p.qubit_island_width,
                    qubit_height=p.height(row, column),
                    upper_qubit_height=p.height(row + 1, column),
                    island_width=p.coupler_island_width,
                    island_height=p.coupler_vertical_height,
                    junction_width=p.coupler_junction_width,
                    arm_width=p.coupler_vertical_arm_width,
                    tip_width=p.coupler_vertical_tip_width,
                    tip_depth=p.coupler_tip_depth,
                    coupling_gap=p.coupling_gap,
                )
            )
    return devices


def route_carrier(devices: list[Device], p: Parameters) -> list[Net]:
    """Route drive, flux and readout in one coordinated band plan.

    Returns:
        All 174 carrier signal objects, with 144 physical package pads.
    """
    nets = []
    for row in range(6):
        y = (row - 2.5) * p.pitch
        for side in (-1, 1):
            targets = []
            for item in devices:
                if item.y != y:
                    continue
                if item.role == "qubit" and (item.x < 0) == (side < 0):
                    targets.extend(
                        [
                            (
                                item.x - 130,
                                y + p.drive_terminal_y,
                                item.name + "_XY",
                                "drive",
                                item.name,
                            ),
                            (item.x + 65, y + 5, item.name + "_Z", "qubit_flux", item.name),
                        ]
                    )
                if item.orientation == "horizontal":
                    bank = (-1 if row % 2 == 0 else 1) if item.x == 0 else (-1 if item.x < 0 else 1)
                    if bank == side:
                        targets.append(
                            (item.x + 65, y + 5, item.name + "_Z", "coupler_flux", item.name)
                        )
            add_controls(nets, targets, y, side, p)
            if row < 5:
                targets = [
                    (item.x + 65, item.y + 5, item.name + "_Z", "coupler_flux", item.name)
                    for item in devices
                    if item.orientation == "vertical"
                    and item.y == y + p.pitch / 2
                    and (item.x < 0) == (side < 0)
                ]
                add_controls(nets, targets, y + p.pitch / 2, side, p, vertical_band=True)
        feed_y = y + 1100
        ports = [(-p.pad_x, feed_y), (p.pad_x, feed_y)]
        nets.append(
            make_net(
                f"RO{row}",
                "feedline",
                [(-p.pad_x + 340, feed_y), (p.pad_x - 340, feed_y)],
                ports,
                f"row{row}",
                core_width=p.readout_core_width,
            )
        )
        for column in range(6):
            x = (column - 2.5) * p.pitch
            target_length = half_wave_length(6.1 + 0.12 * column, p.effective_permittivity)
            lo, hi = 700.0, 1400.0
            for _ in range(32):
                mid = (lo + hi) / 2
                if (
                    length(
                        rounded_points(
                            resonator_points(x, y, mid, p.readout_terminal_y), p.bend_radius
                        )
                    )
                    < target_length
                ):
                    lo = mid
                else:
                    hi = mid
            name = f"Q{row * 6 + column:02}"
            net = make_net(
                name + "_R",
                "resonator",
                resonator_points(x, y, (lo + hi) / 2, p.readout_terminal_y),
                [],
                name,
                p.bend_radius,
                p.readout_core_width,
            )
            net.target_length = target_length
            nets.append(net)
    # Reassign all package pads from one global bank on each die edge.  The
    # former row-local banks duplicated positions when the pitch was changed.
    side_entries = {-1: [], 1: []}
    for net in nets:
        if not net.ports:
            continue
        for index, port in enumerate(net.ports):
            side_entries[-1 if port[0] < 0 else 1].append((net, index))

    # Preserve the transverse order at the entrance to the array on both sides.
    def lane(net):
        if net.role == "feedline":
            return net.points[0][1]
        return next(
            a[1]
            for a, b in zip(reversed(net.points[:-1]), reversed(net.points[1:]), strict=False)
            if abs(a[1] - b[1]) < 1e-6 and abs(a[0] - b[0]) > 100
        )

    assignments = {}
    for side, entries in side_entries.items():
        if len(entries) != 72:
            raise ValueError("Expected 72 package pads per side")
        for slot, (net, index) in enumerate(sorted(entries, key=lambda item: lane(item[0]))):
            assignments[net.name, index] = (side * p.pad_x, (slot - 35.5) * p.pad_pitch)
    for i, net in enumerate(nets):
        if not net.ports:
            continue
        ports = [assignments[net.name, j] for j in range(len(net.ports))]
        ly = lane(net)

        def fan(port, lane_y):
            x, y = port
            sign = 1 if x > 0 else -1
            return [(x - sign * 340, y), (sign * 10950, y), (sign * 8300, lane_y)]

        points = fan(ports[0], ly)
        if net.role == "feedline":
            points += list(reversed(fan(ports[1], ly)))
        else:
            tx, ty = net.points[-1]
            points += [(tx, ly), (tx, ty)]
        nets[i] = make_net(
            net.name,
            net.role,
            points,
            ports,
            net.target,
            p.bend_radius,
            p.readout_core_width if net.role == "feedline" else None,
        )
    return nets


def place_bumps(study: Study) -> list[tuple[float, float]]:
    """Cover each quantum ground component with registered ground bumps.

    Returns:
        Candidate bump centers with clearance on both die surfaces.
    """
    p = study.parameters
    inset = round((p.bump_clearance + p.ubm_diameter / 2) / DBU)
    allowed = (study.qubit_ground & study.carrier_ground).sized(-inset)
    centers: list[tuple[float, float]] = []

    def inside(x: float, y: float, region: kdb.Region) -> bool:
        return not (box(x - 0.01, y - 0.01, x + 0.01, y + 0.01) & region).is_empty()

    for polygon in study.qubit_ground.each():
        component = kdb.Region(polygon)
        area = (component & allowed).merged()
        bbox = area.bbox()
        for pitch in (450, 250):
            for ix in range(
                math.ceil(bbox.left * DBU / pitch), math.floor(bbox.right * DBU / pitch) + 1
            ):
                for iy in range(
                    math.ceil(bbox.bottom * DBU / pitch), math.floor(bbox.top * DBU / pitch) + 1
                ):
                    x, y = ix * pitch, iy * pitch
                    if inside(x, y, area) and all(
                        math.dist((x, y), center) > p.bump_min_center_spacing for center in centers
                    ):
                        centers.append((x, y))
                if pitch == 250 and sum(inside(*point, component) for point in centers) >= 2:
                    break
            if sum(inside(*point, component) for point in centers) >= 2:
                break
    return centers


def build(p: Parameters | None = None) -> Study:
    """Build two fresh masks, without importing any baseline layout.

    Returns:
        Full device, routing and ground geometry.
    """
    p = p or Parameters()
    devices = place_devices(p)
    nets = route_carrier(devices, p)
    qmetal, qenv, cuts = kdb.Region(), kdb.Region(), kdb.Region()
    for item in devices:
        qmetal += item.metal
        qenv += item.envelope
        for junction in item.junctions:
            cuts += junction.cut
    cmetal, cenv = kdb.Region(), kdb.Region()
    for net in nets:
        if net.physical_layer == "base_metal":
            cmetal += net.core
            cenv += net.envelope
    qgap = ((qenv - qmetal) + cuts).merged()
    cgap = (cenv - cmetal).merged()
    study = Study(
        p,
        devices,
        nets,
        qgap,
        cgap,
        (floor(p.qubit_die) - qenv - cuts).merged(),
        (floor(p.carrier_die) - cenv).merged(),
    )
    study.bumps = place_bumps(study)
    return study
