"""Geometry review of current component tables and exported physical masks."""

from collections import Counter
from types import SimpleNamespace

import klayout.db as kdb

from edaq.pdk.qfoundry import DBU, box, to_region
from edaq.qf36_masks import compile_masks, disk, floor, read_layer


def conflicts(items, spacing=0):
    expanded = [
        (name, region.sized(round(spacing / DBU)) if spacing else region) for name, region in items
    ]
    bad = []
    for i, (name, region) in enumerate(expanded):
        bbox = region.bbox()
        for other, shape in items[i + 1 :]:
            if bbox.overlaps(shape.bbox()) and not (region & shape).is_empty():
                bad.append([name, other])
    return bad


def validate_qf36(design, *, masks=None, output=None):
    masks = masks or compile_masks(design)
    p = SimpleNamespace(**design.metadata["qf36_parameters"])
    checks = []

    def record(name, passed, evidence):
        checks.append(dict(name=name, passed=bool(passed), evidence=evidence))

    qgap, cgap, jj, patches = masks.quantum_gap, masks.carrier_gap, masks.junctions, masks.patches
    if output is not None:
        qpath, cpath = output / "qf36_tqtc_qubit.gds", output / "qf36_tqtc_carrier.gds"
        qgap, cgap = read_layer(qpath, (1, 0)), read_layer(cpath, (1, 0), True)
        jj, patches = read_layer(qpath, (2, 0)), read_layer(qpath, (4, 0))
        record("quantum_gds_exact_readback", (qgap ^ masks.quantum_gap).is_empty(), "layer 1/0")
        record(
            "carrier_gds_exact_readback", (cgap ^ masks.carrier_gap).is_empty(), "one x reflection"
        )
        for label, path, source, mirror in [
            ("quantum", qpath, qgap, False),
            ("carrier", cpath, cgap, True),
        ]:
            record(
                label + "_oas_gds_match",
                (read_layer(path.with_suffix(".oas"), (1, 0), mirror) ^ source).is_empty(),
                "exact",
            )
        record(
            "pdk_layers_readback",
            (jj ^ masks.junctions).is_empty() and (patches ^ masks.patches).is_empty(),
            {"junction_layer": "2/0", "patch_layer": "4/0"},
        )
        allowed = [
            {(1, 0), (2, 0), (4, 0), (100, 0), (100, 6), (68, 2), (148, 1), (149, 1)},
            {(1, 0), (100, 0), (20, 2), (21, 2)},
        ]
        illegal: list[tuple[str, str]] = []
        for path, legal in zip((qpath, cpath), allowed, strict=False):
            layout = kdb.Layout()
            layout.read(str(path))
            illegal.extend(
                (path.name, layer.to_s())
                for layer in layout.layer_infos()
                if (layer.layer, layer.datatype) not in legal
            )
        record("physical_layer_whitelist", not illegal, illegal)
        for qlayer, clayer in [((148, 1), (20, 2)), ((149, 1), (21, 2))]:
            record(
                "bump_registration_" + str(qlayer[0]),
                (read_layer(qpath, qlayer) ^ read_layer(cpath, clayer, True)).is_empty(),
                len(masks.bumps),
            )
    qmetal, cmetal = (
        (floor(p.qubit_die_um) - qgap).merged(),
        (floor(p.carrier_die_um) - cgap).merged(),
    )
    roles = Counter(net.component.role for net in masks.routes)
    record(
        "complete_signal_set",
        roles
        == {"drive": 36, "qubit_flux": 36, "coupler_flux": 60, "resonator": 36, "feedline": 6},
        dict(roles),
    )
    record("device_count", len(masks.devices) == 96, {"devices": len(masks.devices)})
    record(
        "physical_junction_patch_counts",
        jj.count() == 192 and patches.count() == 384,
        {"junctions": jj.count(), "patches": patches.count()},
    )
    record("typed_topology", not design.connectivity.validate(), design.connectivity.validate())
    ports = [tuple(pad) for net in masks.routes for pad in net.component.package_ports]
    record("physical_package_pad_count", len(ports) == len(set(ports)) == 144, len(ports))
    bad, islands = [], []
    for device in masks.devices:
        item = device.component
        actual = qmetal.interacting(device.metal).merged()
        if not (actual ^ device.metal).is_empty() or device.metal.count() != 2:
            bad.append(item.name + ": islands shorted, open or grounded")
        for i, island in enumerate(item.islands):
            islands.append((item.name + ".AB"[i + 1], to_region(island)))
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
                bad.append(f"{item.name}.J{index}: wrong/missing patch contacts")
            if (
                any(e.count() != 1 for e in junction["electrodes"])
                or not (junction["metal"] & qmetal).is_empty()
            ):
                bad.append(f"{item.name}.J{index}: electrode disconnected or bypasses patch")
            width = item.jj_width * 1e6
            if abs(junction["overlap"].area() * DBU**2 - width**2) > 1e-6:
                bad.append(f"{item.name}.J{index}: wrong oxide area")
    record("all_squid_electrode_patch_island_contacts", not bad, bad)
    bad = conflicts(islands, p.min_space_um - 0.005)
    record("island_separation", not bad, bad)
    record(
        "quantum_physical_components",
        qmetal.count() == 218,
        {"islands": 192, "ground_regions": masks.quantum_ground.count(), "actual": qmetal.count()},
    )
    bad_caps = []
    for link in design.connectivity.capacitive_links.values():
        a = design.get_component(link.left.component)
        b = design.get_component(link.right.component)
        ca = a.get_terminal(link.left.terminal).node.rsplit(".", 1)[-1]
        cb = b.get_terminal(link.right.terminal).node.rsplit(".", 1)[-1]
        ar, br = to_region(a.islands["AB".index(ca)]), to_region(b.islands["AB".index(cb)])
        if not (ar.sized(11995) & br).is_empty() or (ar.sized(12005) & br).is_empty():
            bad_caps.append(link.name)
    record(
        "all_120_physical_capacitive_gaps",
        not bad_caps and len(design.connectivity.capacitive_links) == 120,
        bad_caps,
    )
    cores = [(net.component.name, net.core) for net in masks.routes]
    short = conflicts(cores)
    record(
        "all_signal_pairs_no_overlap",
        not short,
        {"pairs_checked": len(cores) * (len(cores) - 1) // 2, "conflicts": short},
    )
    close = conflicts(cores, p.min_space_um - 0.005)
    record("signal_spacing_6um", not close, close)
    webs = conflicts([(n.component.name, n.envelope) for n in masks.routes], p.min_space_um - 0.005)
    record("cpw_ground_web_6um", not webs, webs)
    ground = cmetal.interacting(
        box(
            -p.carrier_die_um / 2,
            -p.carrier_die_um / 2,
            -p.carrier_die_um / 2 + 10,
            -p.carrier_die_um / 2 + 10,
        )
    ).merged()
    bad, target_errors, length_errors = [], [], []
    for net in masks.routes:
        item = net.component
        physical = cmetal.interacting(net.core).merged()
        flux = item.role in {"qubit_flux", "coupler_flux"}
        expected = ground if flux else net.core
        if (
            net.core.count() != 1
            or physical.count() != 1
            or not (physical ^ expected).is_empty()
            or not (net.core - cmetal).is_empty()
        ):
            bad.append(item.name)
        if item.target:
            target = design.get_component(item.target)
            terminal = "flux" if flux else "readout" if item.role == "resonator" else "drive"
            position = item.centerline_points[0 if item.role == "resonator" else -1]
            if math_dist(position, target.get_terminal(terminal).position) > 1e-9:
                target_errors.append(item.name)
        length_target = design.connectivity.nets[item.name].metadata.get(
            "unloaded_target_length_um"
        )
        if length_target is not None:
            length_errors.append(abs(item.get_length() * 1e6 - length_target))
    record("all_pad_to_end_conductors_and_flux_grounding", not bad, bad)
    record("all_control_readout_target_registration", not target_errors, target_errors)
    record(
        "carrier_physical_components",
        cmetal.count() == 79,
        {"actual": cmetal.count(), "expected": 79},
    )
    record(
        "resonator_unloaded_lengths",
        len(length_errors) == 36 and max(length_errors) < 0.01,
        {"max_error_um": max(length_errors, default=0)},
    )
    for label, metal, gap, size in [
        ("quantum", qmetal, qgap, p.qubit_die_um),
        ("carrier", cmetal, cgap, p.carrier_die_um),
    ]:
        width = metal.width_check(round((p.min_width_um - 0.005) / DBU))
        spacing = metal.space_check(round((p.min_space_um - 0.005) / DBU))
        record(label + "_metal_width", width.is_empty(), width.count())
        record(label + "_metal_spacing", spacing.is_empty(), spacing.count())
        record(label + "_die_enclosure", (gap - floor(size)).is_empty(), "mask within die")
    bumps, bad = kdb.Region(), []
    for x, y in masks.bumps:
        bumps += disk(x, y, p.bump_diameter_um)
        guard = disk(x, y, p.ubm_diameter_um).sized(round(p.bump_clearance_um / DBU))
        if (
            not (guard - masks.quantum_ground).is_empty()
            or not (guard - masks.carrier_ground).is_empty()
        ):
            bad.append([x, y])
    record("bump_clearance_both_dies", not bad, bad)
    coverage = [(kdb.Region(poly) & bumps).merged().count() for poly in masks.quantum_ground.each()]
    record("ground_region_bump_coverage", bool(coverage) and min(coverage) >= 2, coverage)
    return dict(
        status="geometry_review_passed" if all(c["passed"] for c in checks) else "geometry_failed",
        geometry_passed=all(c["passed"] for c in checks),
        checks=checks,
        fabrication_released=False,
        scope="Local geometry, connectivity, layer and export checks; reference parity is reported separately",
    )


def math_dist(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
