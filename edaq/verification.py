"""Process-aware physical checks shared by compiled designs of any size."""

from collections import Counter
from typing import Any

import klayout.db as kdb

from edaq.core.routing import RoutedComponent
from edaq.interfaces.connections import terminal_states
from edaq.pdk.qfoundry import DBU, box, to_region


def component_regions(design):
    regions: dict[tuple[str, str, bool], kdb.Region] = {}
    for row in design.geometry.polygons.itertuples():
        if row.helper:
            continue
        key = row.component_name, row.layer, bool(row.subtract)
        regions.setdefault(key, kdb.Region())
        regions[key] += to_region(row.geometry)
    return {key: value.merged() for key, value in regions.items()}


def resolved_masks(design, regions=None):
    regions = component_regions(design) if regions is None else regions
    result = {}
    for chip in ("quantum", "carrier"):
        core, envelope = kdb.Region(), kdb.Region()
        for item in design.components.values():
            if item.chip == chip:
                core += regions.get((item.name, "base_metal", False), kdb.Region())
                envelope += regions.get((item.name, "base_metal", True), kdb.Region())
        size = design.chips[chip]["size"]
        floor = box(-size[0] * 5e5, -size[1] * 5e5, size[0] * 5e5, size[1] * 5e5)
        gap = (envelope - core).merged()
        result[chip] = {
            "gap": gap,
            "metal": (floor - gap).merged(),
            "signals": core.merged(),
            "floor": floor,
            "ground": (floor - envelope).merged(),
        }
    return result


def conflicts(items, spacing=0):
    bad = []
    delta = max(0, round(spacing / DBU))
    for i, (name, shape) in enumerate(items):
        expanded = shape.sized(delta) if delta else shape
        bounds = expanded.bbox()
        for other, right in items[i + 1 :]:
            if bounds.overlaps(right.bbox()) and not (expanded & right).is_empty():
                bad.append([name, other])
    return bad


def validate_compiled(design):
    regions = component_regions(design)
    masks = resolved_masks(design, regions)
    rules = design.pdk.technology.rules
    # Conservative 5 nm tolerance covers arc sampling/grid Boolean rounding only.
    tolerance = 0.005
    checks = []

    def record(name, passed, evidence):
        checks.append({"name": name, "passed": bool(passed), "evidence": evidence})

    unmapped = sorted(
        {
            semantic
            for (_, semantic, _), region in regions.items()
            if not region.is_empty() and semantic not in design.pdk.technology.layers
        }
    )
    record("process_layer_mapping", not unmapped, unmapped)
    record("typed_topology", not design.connectivity.validate(), design.connectivity.validate())
    try:
        states = terminal_states(design)
        record("terminal_capacity_and_termination", True, dict(Counter(states.values())))
    except ValueError as exc:
        record("terminal_capacity_and_termination", False, str(exc))
    routes: list[tuple[RoutedComponent, kdb.Region, kdb.Region]] = []
    devices: list[tuple[Any, kdb.Region, kdb.Region]] = []
    for item in design.components.values():
        core = regions.get((item.name, "base_metal", False), kdb.Region())
        envelope = regions.get((item.name, "base_metal", True), kdb.Region())
        (routes if isinstance(item, RoutedComponent) else devices).append((item, core, envelope))
    cores = [(item.name, core) for item, core, _ in routes]
    bad = conflicts(cores)
    record(
        "all_signal_pairs_no_overlap",
        not bad,
        {"pairs_checked": len(cores) * (len(cores) - 1) // 2, "conflicts": bad},
    )
    bad = conflicts(cores, rules.min_space * 1e6 - tolerance)
    record("signal_spacing", not bad, bad)
    # Some archived launch pads intentionally merge their etch envelopes. Signal
    # separation remains mandatory; modern layouts additionally reserve a ground web.
    modern = [r for r in routes if r[0].launcher_style != "v1"]
    bad = conflicts([(i.name, env) for i, _, env in modern], rules.min_space * 1e6 - tolerance)
    record("cpw_ground_web", not bad, bad)
    bad = conflicts(
        [(item.name, core) for item, core, _ in devices], rules.min_space * 1e6 - tolerance
    )
    record("device_separation", not bad, bad)
    qmetal, cmetal = masks["quantum"]["metal"], masks["carrier"]["metal"]
    bad = []
    for item, core, _ in devices:
        actual = qmetal.interacting(core).merged()
        if not (actual ^ core).is_empty():
            bad.append(item.name)
    record("device_isolation_and_unused_port_seals", not bad, bad)
    bad, gaps = [], []
    for link in design.connectivity.capacitive_links.values():
        a = regions[link.left.component, "base_metal", False]
        b = regions[link.right.component, "base_metal", False]
        gap = link.gap * 1e6
        gaps.append(gap)
        if (
            not (a.sized(round((gap - tolerance) / DBU)) & b).is_empty()
            or (a.sized(round((gap + tolerance) / DBU)) & b).is_empty()
        ):
            bad.append(link.name)
    record("physical_capacitive_gaps", not bad, {"links_checked": len(gaps), "failed": bad})
    bad = []
    for item, _, _ in devices:
        if not hasattr(type(item), "make_squid"):
            continue
        patches = regions.get((item.name, "patch", False), kdb.Region())
        for index, junction in enumerate(item.junctions):
            local = patches.interacting(junction["patch"]).merged()
            contacts = []
            for polygon in local.each():
                patch = kdb.Region(polygon)
                es = [i for i, e in enumerate(junction["electrodes"]) if not (patch & e).is_empty()]
                qs = [
                    i
                    for i, island in enumerate(item.islands)
                    if not (patch & to_region(island)).is_empty()
                ]
                contacts.append((es, qs))
            if (
                sorted(contacts) != [([0], [0]), ([1], [1])]
                or not (local ^ junction["patch"]).is_empty()
            ):
                bad.append(f"{item.name}.J{index}")
    record("junction_patch_island_contacts", not bad, bad)
    ground = max(cmetal.each(), key=lambda poly: poly.area())
    ground = kdb.Region(ground)
    bad, targets, lengths = [], [], []
    for item, core, _ in routes:
        actual = cmetal.interacting(core).merged()
        flux = item.role in {"qubit_flux", "coupler_flux"}
        expected = ground if flux else core
        if core.count() != 1 or actual.count() != 1 or not (actual ^ expected).is_empty():
            bad.append(item.name)
        if item.target:
            terminal = design.get_component(item.target).get_terminal(item.target_terminal)
            point = item.centerline_points[0 if item.role == "resonator" else -1]
            if (
                sum((a - b) ** 2 for a, b in zip(point, terminal.position, strict=False))
                > rules.grid**2
            ):
                targets.append(item.name)
        target = design.connectivity.nets[item.name].metadata.get("unloaded_target_length_um")
        if target is not None:
            lengths.append(abs(item.get_length() * 1e6 - target))
    record("pad_to_end_connectivity_and_flux_grounding", not bad, bad)
    record("target_registration", not targets, targets)
    record(
        "resonator_lengths",
        bool(lengths) and max(lengths) < 0.01,
        {"count": len(lengths), "max_error_um": max(lengths, default=0)},
    )
    ports = [tuple(pad) for item, _, _ in routes for pad in item.package_ports]
    record("unique_package_ports", len(ports) == len(set(ports)), len(ports))
    if "ground_bump_policy" in design.metadata:
        from edaq.packaging import check_ground_bumps

        passed, evidence = check_ground_bumps(design, masks)
        record("registered_ground_bump_coverage_and_clearance", passed, evidence)
    for chip, mask in masks.items():
        width = mask["metal"].width_check(round((rules.min_width * 1e6 - tolerance) / DBU))
        space = mask["metal"].space_check(round((rules.min_space * 1e6 - tolerance) / DBU))
        record(chip + "_width", width.is_empty(), width.count())
        record(chip + "_space", space.is_empty(), space.count())
        record(chip + "_enclosure", (mask["gap"] - mask["floor"]).is_empty(), "mask inside die")
    return {
        "geometry_passed": all(c["passed"] for c in checks),
        "checks": checks,
        "fabrication_released": False,
        "technology": design.pdk.technology.name,
        "scope": "Planar topology, physical connectivity, gaps, process dimensions and die enclosure; no EM qualification",
    }
