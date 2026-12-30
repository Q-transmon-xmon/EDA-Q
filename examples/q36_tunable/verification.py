# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Extract conductor components from exported masks and check their contracts."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

import klayout.db as kdb

from edaq.packaging import disk
from edaq.pdk.qfoundry import DBU, box

from .export import read_layer
from .layout import floor

if TYPE_CHECKING:
    from pathlib import Path

    from .devices import Device
    from .model import Study


def conflicts(items: list[tuple[str, kdb.Region]], spacing: float) -> list[list[str]]:
    """Return every conductor pair closer than the specified separation."""
    delta = round(spacing / DBU)
    expanded = [(name, region.sized(delta) if delta else region) for name, region in items]
    bad = []
    for i, (name, region) in enumerate(expanded):
        bbox = region.bbox()
        for other, shape in items[i + 1 :]:
            if bbox.overlaps(shape.bbox()) and not (region & shape).is_empty():
                bad.append([name, other])
    return bad


def terminal_errors(item: Device, qmetal: kdb.Region, patches: kdb.Region) -> list[str]:
    """Check both junction electrode-to-patch-to-island connections.

    Returns:
        Errors including disconnected electrodes, ground contacts or bypasses.
    """
    bad = []
    components = {polygon.bbox().to_s(): kdb.Region(polygon) for polygon in qmetal.each()}
    physical = [components.get(island.bbox().to_s(), kdb.Region()) for island in item.islands]
    if any(
        not (actual ^ expected).is_empty()
        for actual, expected in zip(physical, item.islands, strict=True)
    ):
        bad.append(item.name + ": island open, short, or grounded")
    for index, jj in enumerate(item.junctions):
        local_patches = patches.interacting(jj.patch).merged()
        if local_patches.count() != 2 or not (local_patches ^ jj.patch).is_empty():
            bad.append(f"{item.name}.J{index}: patch missing or merged")
        contacts = []
        for polygon in local_patches.each():
            patch = kdb.Region(polygon)
            electrodes = [
                i for i, electrode in enumerate(jj.electrodes) if not (patch & electrode).is_empty()
            ]
            islands = [i for i, island in enumerate(physical) if not (patch & island).is_empty()]
            contacts.append((electrodes, islands))
        if sorted(contacts) != [([0], [0]), ([1], [1])]:
            bad.append(f"{item.name}.J{index}: wrong terminal contacts {contacts}")
        if any(electrode.count() != 1 for electrode in jj.electrodes) or jj.overlap.count() != 1:
            bad.append(f"{item.name}.J{index}: disconnected electrode or invalid oxide overlap")
        if not (jj.metal & qmetal).is_empty():
            bad.append(f"{item.name}.J{index}: direct base-metal contact bypasses patch process")
    return bad


def verify(study: Study, output: Path) -> dict:
    """Verify the actual GDS masks, complete net set, and SQUID terminal graph.

    Returns:
        Check results with a separate fabrication-release status.
    """
    p = study.parameters
    checks = []

    def record(name: str, passed: object, evidence: object) -> None:
        checks.append({"name": name, "passed": bool(passed), "evidence": evidence})

    qfile, cfile = output / "qf36_tqtc_qubit.gds", output / "qf36_tqtc_carrier.gds"
    qgap = read_layer(qfile, (1, 0))
    cgap = read_layer(cfile, (1, 0), mirror=True)
    jjmetal, patches = read_layer(qfile, (2, 0)), read_layer(qfile, (4, 0))
    qmetal = (floor(p.qubit_die) - qgap).merged()
    cmetal = (floor(p.carrier_die) - cgap).merged()
    record("qubit_gds_readback", (qgap ^ study.qubit_gap).is_empty(), "exact negative-mask match")
    record("carrier_gds_readback", (cgap ^ study.carrier_gap).is_empty(), "exact mask comparison")
    for name, path, source, mirror in (
        ("qubit", qfile, qgap, False),
        ("carrier", cfile, cgap, True),
    ):
        record(
            name + "_oas_matches_gds",
            (read_layer(path.with_suffix(".oas"), (1, 0), mirror=mirror) ^ source).is_empty(),
            "independent GDS/OASIS serialization",
        )
    record(
        "device_budget",
        len(study.qubits) == 36 and len(study.couplers) == 60,
        {"qubits": len(study.qubits), "couplers": len(study.couplers)},
    )
    roles = Counter(net.role for net in study.nets)
    record(
        "complete_carrier_net_set",
        roles
        == {"drive": 36, "qubit_flux": 36, "coupler_flux": 60, "resonator": 36, "feedline": 6},
        dict(roles),
    )
    ports = [(net, point) for net in study.nets for point in net.ports]
    banks = [sorted(y for _, (x, y) in ports if sign * x > 0) for sign in (-1, 1)]
    record(
        "wirebond_pad_pitch",
        all(
            len(bank) == 72
            and all(b - a >= p.pad_pitch for a, b in zip(bank, bank[1:], strict=False))
            for bank in banks
        ),
        {"required_um": p.pad_pitch},
    )
    resonators = [net for net in study.nets if net.role == "resonator"]
    maximum_error = max(abs(net.length - net.target_length) for net in resonators)
    minimum_radius = min(net.radius for net in study.nets)
    record("minimum_route_bend_radius", minimum_radius >= 50, {"minimum_um": minimum_radius})
    record(
        "resonator_centerline_lengths",
        maximum_error <= DBU,
        {"count": len(resonators), "max_error_um": maximum_error, "grid_um": DBU},
    )
    record(
        "physical_package_ports",
        len(ports) == 144 and len({point for _, point in ports}) == 144,
        {
            "count": len(ports),
            "left": sum(point[0] < 0 for _, point in ports),
            "right": sum(point[0] > 0 for _, point in ports),
        },
    )
    record(
        "junction_and_patch_counts",
        jjmetal.count() == 192 and patches.count() == 384,
        {"junctions": jjmetal.count(), "patches": patches.count()},
    )
    junction_source, patch_source = kdb.Region(), kdb.Region()
    for device in study.devices:
        for junction in device.junctions:
            junction_source += junction.metal
            patch_source += junction.patch
    record(
        "junction_and_patch_readback",
        (junction_source ^ jjmetal).is_empty() and (patch_source ^ patches).is_empty(),
        "all junction and patch shapes retained",
    )
    bad_terminals = [
        error for device in study.devices for error in terminal_errors(device, qmetal, patches)
    ]
    record("all_squid_terminal_connections", not bad_terminals, bad_terminals)
    record(
        "oxide_overlap_areas",
        all(
            abs(
                jj.overlap.area() * DBU**2
                - (
                    p.junction_area(*divmod(int(device.name[1:]), 6))
                    if device.role == "qubit"
                    else p.coupler_junction_width**2
                )
            )
            < 1e-6
            for device in study.devices
            for jj in device.junctions
        ),
        {
            "qubit_widths_um": p.qubit_group_junction_widths or (0.25,),
            "expected_qubit_areas_um2": p.qubit_group_junction_areas or (0.0625,),
            "coupler_width_um": p.coupler_junction_width,
            "electrical_calibration": "nominal_foundry_request",
        },
    )
    islands = [
        (device.name + suffix, island)
        for device in study.devices
        for suffix, island in zip((".A", ".B"), device.islands, strict=True)
    ]
    shorts = conflicts(islands, p.min_space - 0.005)
    record("device_island_separation", not shorts, shorts)
    all_islands = kdb.Region()
    for _, island in islands:
        all_islands += island
    qground = (qmetal - all_islands).merged()
    record(
        "no_extra_floating_coupling_bars",
        qmetal.count() == 192 + study.qubit_ground.count()
        and (qground ^ study.qubit_ground).is_empty(),
        {
            "physical_components": qmetal.count(),
            "oscillator_islands": 192,
            "ground_components": qground.count(),
        },
    )
    by_name = {device.name: device for device in study.devices}
    cap_errors, edges = [], []
    for coupler in study.couplers:
        a, b = (by_name[name] for name in coupler.neighbors)
        if abs(a.x - b.x) + abs(a.y - b.y) != p.pitch:
            cap_errors.append(coupler.name + ": non-nearest neighbor")
        edges.append(tuple(sorted(coupler.neighbors)))
        contacts = (
            ((0, a, 0), (1, b, 1))
            if coupler.orientation == "horizontal"
            else ((1, a, 0), (0, b, 1))
        )
        for ci, qubit, qi in contacts:
            c_island, q_island = coupler.islands[ci], qubit.islands[qi]
            if (
                not (c_island.sized(round((p.coupling_gap - 0.005) / DBU)) & q_island).is_empty()
                or (c_island.sized(round((p.coupling_gap + 0.005) / DBU)) & q_island).is_empty()
            ):
                cap_errors.append(coupler.name + ": coupling gap differs from parameters")
    record("sixty_capacitive_neighbor_links", not cap_errors and len(set(edges)) == 60, cap_errors)
    conductor_items = [(net.name, net.core) for net in study.nets]
    shorts = conflicts(conductor_items, 0)
    spacing = conflicts(conductor_items, p.min_space - 0.005)
    webs = conflicts([(net.name, net.envelope) for net in study.nets], p.min_space - 0.005)
    record(
        "all_carrier_signal_pairs_no_overlap",
        not shorts,
        {"pairs_checked": 15051, "conflicts": shorts},
    )
    record("all_carrier_signal_pairs_spacing", not spacing, spacing)
    record(
        "all_cpw_envelopes_separated", not webs, {"minimum_ground_web_um": 6.0, "conflicts": webs}
    )
    bad_nets, bad_targets, bad_ports = [], [], []
    # Flux shorts belong to the shared ground conductor; all other signals are isolated.
    cground = cmetal.interacting(
        box(
            -p.carrier_die / 2, -p.carrier_die / 2, -p.carrier_die / 2 + 10, -p.carrier_die / 2 + 10
        )
    ).merged()
    for net in study.nets:
        physical = cmetal.interacting(net.core).merged()
        flux = net.role in {"qubit_flux", "coupler_flux"}
        if net.core.count() != 1 or not (net.core - cmetal).is_empty() or physical.count() != 1:
            bad_nets.append(net.name + ": conductor broken or missing")
        if flux and not (physical ^ cground).is_empty():
            bad_nets.append(net.name + ": flux line not grounded")
        if not flux and not (physical ^ net.core).is_empty():
            bad_nets.append(net.name + ": unintended short")
        for x, y in net.ports:
            pad = box(x - 145, y - 45, x + 145, y + 45)
            if not (pad - physical).is_empty():
                bad_ports.append(net.name)
        if net.role == "feedline":
            continue
        target = by_name[net.target]
        x, y = net.points[0] if net.role == "resonator" else net.points[-1]
        if flux:
            if (x, y) != (target.x + 65, target.y + 5):
                bad_targets.append(net.name)
        elif not (box(x - 15, y - 15, x + 15, y + 15) - target.metal).is_empty():
            bad_targets.append(net.name)
    record("pad_to_terminal_connectivity", not bad_nets, bad_nets)
    record("pads_exist_in_exported_metal", not bad_ports, bad_ports)
    record("control_and_readout_target_registration", not bad_targets, bad_targets)
    record(
        "carrier_component_count",
        cmetal.count() == 79,
        {
            "isolated_signals": 78,
            "common_ground_including_flux_shorts": 1,
            "observed": cmetal.count(),
        },
    )
    errors = [
        abs(net.length - net.target_length) for net in study.nets if net.target_length is not None
    ]
    record(
        "unloaded_resonator_length",
        max(errors) < 0.01,
        {"max_error_um": max(errors), "loaded_EM": "pending"},
    )
    for name, metal, gap, size in (
        ("qubit", qmetal, qgap, p.qubit_die),
        ("carrier", cmetal, cgap, p.carrier_die),
    ):
        width = metal.width_check(round((p.min_width - 0.005) / DBU))
        space = metal.space_check(round((p.min_space - 0.005) / DBU))
        record(name + "_exported_base_metal_width", width.is_empty(), width.count())
        record(name + "_exported_base_metal_space", space.is_empty(), space.count())
        record(name + "_die_enclosure", (gap - floor(size)).is_empty(), "negative mask within die")
        markers = kdb.Layout()
        markers.dbu = DBU
        cell = markers.create_cell(name.upper() + "_DRC_MARKERS")
        cell.shapes(markers.layer(900, 0)).insert(width.polygons(1000))
        cell.shapes(markers.layer(901, 0)).insert(space.polygons(1000))
        markers.write(str(output / (name + "_drc_markers.gds")))
    ubm_q, ubm_c = read_layer(qfile, (148, 1)), read_layer(cfile, (20, 2), mirror=True)
    bump_q, bump_c = read_layer(qfile, (149, 1)), read_layer(cfile, (21, 2), mirror=True)
    record(
        "registered_bump_masks",
        (ubm_q ^ ubm_c).is_empty()
        and (bump_q ^ bump_c).is_empty()
        and bump_q.count() == len(study.bumps),
        {"count": bump_q.count(), "qualification": "bond process pending"},
    )
    bad_bumps = []
    for i, (x, y) in enumerate(study.bumps):
        guard = disk(x, y, p.ubm_diameter).sized(round(p.bump_clearance / DBU))
        if not (guard - qground).is_empty() or not (guard - study.carrier_ground).is_empty():
            bad_bumps.append(i)
    record("bump_clearance_on_both_dies", not bad_bumps, bad_bumps)
    counts = [(kdb.Region(polygon) & bump_q).merged().count() for polygon in qground.each()]
    record("all_quantum_ground_regions_bonded", bool(counts) and min(counts) >= 2, counts)
    record(
        "carrier_ground_connected",
        cground.count() == 1 and (ubm_c - cground).is_empty(),
        cground.count(),
    )
    fields = [
        (item.name, box(item.x - 100, item.y - 80, item.x + 100, item.y + 80))
        for item in study.devices
    ]
    record("junction_writefields_disjoint", not conflicts(fields, 0), len(fields))
    allowed = [
        {(1, 0), (2, 0), (4, 0), (100, 0), (100, 6), (68, 2), (148, 1), (149, 1)},
        {(1, 0), (22, 2), (22, 3), (100, 0), (20, 2), (21, 2)},
    ]
    illegal = []
    for path, legal in zip((qfile, cfile), allowed, strict=True):
        layout = kdb.Layout()
        layout.read(str(path))
        illegal.extend(
            (path.name, info.to_s())
            for info in layout.layer_infos()
            if (info.layer, info.datatype) not in legal
        )
    record("physical_mask_layer_whitelist", not illegal, illegal)
    return {
        "status": "geometry_review_passed"
        if all(item["passed"] for item in checks)
        else "geometry_failed",
        "geometry_passed": all(item["passed"] for item in checks),
        "checks": checks,
        "fabrication_released": False,
        "pending": [
            "foundry full DRC and 20 mm / 24 mm die acceptance",
            "bonding metallurgy, gap, alignment, UBM layer assignment and frame",
            "junction resistance, critical current and evaporation calibration",
            "full capacitance matrix, coupler modes, residual ZZ and flux mutual inductance",
            "loaded readout frequencies, external Q, Purcell filtering and crosstalk",
            "package launchers, ground bonds and enclosure modes",
        ],
    }
