"""Verify the assembled Q64 oscillator connectivity and flip-chip ground bumps from masks."""

import json
import math
from itertools import product
from pathlib import Path

import klayout.db as k
from scipy.spatial import cKDTree
from shapely.geometry import Polygon


def _read(path):
    layout = k.Layout()
    layout.read(str(path))
    if len(layout.top_cells()) != 1:
        raise ValueError(f"{Path(path).name}: expected one top cell")
    return layout


def _region(layout, pair):
    index = layout.find_layer(*pair)
    if index is None:
        raise ValueError(f"Missing mask layer {pair}")
    result = k.Region(layout.top_cell().begin_shapes_rec(index)).merged()
    if result.is_empty():
        raise ValueError(f"Empty mask layer {pair}")
    return result


def _outline(layout):
    # Older packages represent the die perimeter as a thin rectangular frame.
    return k.Region(_region(layout, (100, 0)).bbox())


def _components(region):
    return [k.Region(poly) for poly in region.each()]


def _polygon(region):
    (polygon,) = region.each()

    def ring(points):
        return [(p.x, p.y) for p in points]

    return Polygon(
        ring(polygon.each_point_hull()),
        [ring(polygon.each_point_hole(i)) for i in range(polygon.holes())],
    )


def _range(values):
    return [round(float(min(values)), 6), round(float(max(values)), 6)]


def _check_contacts(name, electrodes, branches, patches, dbu):
    assigned = set()
    base_areas = []
    branch_areas = []
    for patch in patches:
        touching_pads = [(i, (patch & pad).area()) for i, pad in enumerate(electrodes)]
        touching_jjs = [(i, (patch & jj).area()) for i, jj in enumerate(branches)]
        pads = [(i, area) for i, area in touching_pads if area > 0]
        jjs = [(i, area) for i, area in touching_jjs if area > 0]
        if len(pads) != 1 or len(jjs) != 1:
            raise ValueError(f"{name}: patch must land on one electrode and one branch")
        assigned.add((pads[0][0], jjs[0][0]))
        base_areas.append(pads[0][1] * dbu**2)
        branch_areas.append(jjs[0][1] * dbu**2)
    if assigned != set(product(range(2), repeat=2)):
        raise ValueError(f"{name}: both junction branches must bridge the two electrodes")
    return base_areas, branch_areas


def verify_qubits(mask_path, cells_dir, devices):
    """Verify every declared oscillator on a negative-tone quantum-die GDS or OAS."""
    devices = list(devices)
    layout = _read(mask_path)
    dbu = layout.dbu
    metal = (_outline(layout) - _region(layout, (1, 0))).merged()
    ubm = _region(layout, (148, 1))
    floating = _components(metal.not_interacting(ubm))
    bounds = [part.bbox() for part in floating]
    if not devices or len(floating) != 2 * len(devices):
        raise ValueError(f"Expected {2 * len(devices)} isolated electrodes, found {len(floating)}")
    fine = {i: _region(layout, (i, 0)) for i in (2, 4)}
    by_role = {}
    for role, name in [("qubit", "transmon"), ("coupler", "coupler")]:
        template = _read(Path(cells_dir) / (name + ".oas"))
        if template.dbu != dbu:
            raise ValueError("Mask and template grids differ")
        by_role[role] = {
            "plates": [_region(template, (200, i)) for i in (0, 1)],
            "fine": {i: _region(template, (i, 0)) for i in (2, 4)},
        }
    used = set()
    by_id = {}
    expected_fine = {i: k.Region() for i in fine}
    base_overlap = []
    jj_overlap = []
    areas = {"qubit": [], "coupler": []}
    qubit_xor = []
    for d in devices:
        name, role = d["id"], d["role"]
        if d["kind"] != "tunable" or name in by_id:
            raise ValueError(f"{name}: duplicate or non-tunable Q64 device")
        transform = k.Trans(round(d["x_um"] / dbu), round(d["y_um"] / dbu))
        shapes = by_role[role]
        pads = []
        for reference in shapes["plates"]:
            plate = reference.transformed(transform)
            box = plate.bbox()
            hits = [
                i
                for i, bound in enumerate(bounds)
                if bound.overlaps(box) and not (plate & floating[i]).is_empty()
            ]
            if len(hits) != 1 or hits[0] in used:
                raise ValueError(f"{name}: electrode open, shorted, or grounded")
            i = hits[0]
            actual = floating[i]
            # Fracturing large negative-etch polygons can move a diagonal endpoint by one dbu.
            if not (plate - actual.sized(1)).is_empty():
                raise ValueError(f"{name}: clipped capacitor electrode in exported mask")
            if role == "qubit":
                if not (actual - plate.sized(1)).is_empty():
                    raise ValueError(f"{name}: unexpected metal on qubit electrode")
                qubit_xor.append((actual ^ plate).area() * dbu**2)
            used.add(i)
            pads.append(actual)
            areas[role].append(actual.area() * dbu**2)
        by_id[name] = [_polygon(pad) for pad in pads]
        local_fine = {}
        for layer, pattern in shapes["fine"].items():
            target = pattern.transformed(transform)
            expected_fine[layer].insert(target)
            # Slice the real mask at this oscillator. Exact whole-mask XOR below detects
            # additions and omissions outside the local windows as well as within them.
            local_fine[layer] = _components(fine[layer] & k.Region(target.bbox()))
        if len(local_fine[2]) != 2 or len(local_fine[4]) != 4:
            raise ValueError(f"{name}: wrong number of junction branches or contacts")
        base, branch = _check_contacts(name, pads, local_fine[2], local_fine[4], dbu)
        base_overlap.extend(base)
        jj_overlap.extend(branch)
    for layer, expected in expected_fine.items():
        if not (expected ^ fine[layer]).is_empty():
            raise ValueError(f"Placed foundry template differs from exported layer {layer}/0")
    gaps = []
    for d in devices:
        if d["role"] == "coupler":
            endpoints = d["neighbors"]
            if len(set(endpoints)) != 2:
                raise ValueError(f"{d['id']}: two distinct neighbors required")
            near = []
            for name in endpoints:
                distances = [
                    min(arm.distance(pad) for pad in by_id[name]) * dbu for arm in by_id[d["id"]]
                ]
                near.append(distances.index(min(distances)))
                gaps.append(min(distances))
            if len(set(near)) != 2:
                raise ValueError(f"{d['id']}: same coupler electrode faces both qubits")
    if gaps and any(abs(gap - 12) > dbu for gap in gaps):
        raise ValueError(f"Coupler-to-neighbor gap differs from the 12 um design: {_range(gaps)}")
    return {
        "devices_verified": len(devices),
        "isolated_electrodes": len(used),
        "ground_metal_components_with_ubm": metal.count() - len(used),
        "junction_branches": fine[2].count(),
        "bandages": fine[4].count(),
        "bandage_to_base_overlap_um2": _range(base_overlap),
        "bandage_to_junction_overlap_um2": _range(jj_overlap),
        "electrode_area_um2": {role: _range(values) for role, values in areas.items() if values},
        "qubit_electrode_max_xor_vs_template_um2": round(max(qubit_xor), 6),
        "coupler_neighbor_interfaces": len(gaps),
        "coupler_to_neighbor_gap_um": _range(gaps) if gaps else [],
    }


def verify_bumps(qubit_mask_path, carrier_mask_path, process):
    """Check mating footprints, ground landing, diameters, spacing and die-edge clearance."""
    if not isinstance(process, dict):
        process = json.loads(Path(process).read_text(encoding="utf-8-sig"))
    rules = process["bump"]
    dies = {"qubit": _read(qubit_mask_path), "carrier": _read(carrier_mask_path)}
    dbu = dies["qubit"].dbu
    if dies["carrier"].dbu != dbu:
        raise ValueError("Qubit and carrier mask grids differ")
    reference = {}
    edge_clearances = {}
    for die, layout in dies.items():
        layers = {}
        for kind in ("ubm", "bump"):
            pair = tuple(map(int, process["mask_layers"][die + "_" + kind].split("/")))
            region = _region(layout, pair)
            if die == "carrier":
                if not (reference[kind] ^ region.transformed(k.Trans(k.Trans.M90))).is_empty():
                    raise ValueError(f"Unregistered {kind} polygons across the two dies")
            else:
                reference[kind] = region
            layers[kind] = region
        bumps, ubm = layers["bump"], layers["ubm"]
        if bumps.count() != ubm.count() or not (bumps - ubm).is_empty():
            raise ValueError(f"{die}: indium bump does not land within a corresponding UBM")
        outline = _outline(layout)
        etch = _region(layout, (1, 0))
        if not ((ubm & etch) + (ubm - outline)).is_empty():
            raise ValueError(f"{die}: UBM extends beyond base metal")
        if die == "carrier":
            # The carrier frame exposes the common ground around its perimeter.
            rim = outline - outline.sized(-1)
            ground = (outline - etch).merged().interacting(rim)
            if not (ubm - ground).is_empty():
                raise ValueError("A carrier UBM lands on an isolated signal conductor")
        frame, field = outline.bbox(), ubm.bbox()
        edge = (
            min(
                field.left - frame.left,
                frame.right - field.right,
                field.bottom - frame.bottom,
                frame.top - field.top,
            )
            * dbu
        )
        if edge < rules["edge_clearance_um"] - dbu / 2:
            raise ValueError(f"{die}: insufficient UBM-to-die-edge clearance ({edge} um)")
        edge_clearances[die] = round(edge, 6)
    centers = {}
    for kind, dimension in [("bump", "diameter_um"), ("ubm", "ubm_diameter_um")]:
        nominal = rules[dimension] / dbu
        centers[kind] = set()
        for poly in reference[kind].each():
            bb = poly.bbox()
            ctr = bb.center()
            if abs(bb.width() - nominal) > 0.5 or abs(bb.height() - nominal) > 0.5:
                raise ValueError(f"Unexpected {kind} diameter")
            # The polygon is a discretized disk. Both its radial coordinates and its
            # area distinguish disks from rectangles or sparse inscribed polygons.
            if (
                poly.holes()
                or any(abs(p.distance(ctr) - nominal / 2) > 1 for p in poly.each_point_hull())
                or not 0.99 < poly.area() / (math.pi * (nominal / 2) ** 2) < 1.01
            ):
                raise ValueError(f"Malformed {kind} disk")
            centers[kind].add((ctr.x, ctr.y))
    if centers["bump"] != centers["ubm"]:
        raise ValueError("Offset between indium and UBM centers")
    xy = sorted(centers["bump"])
    if len(xy) < 2:
        raise ValueError("Expected multiple registered ground contacts")
    distances, _ = cKDTree(xy).query(xy, k=2)
    min_pitch = float(min(distances[:, 1]) * dbu)
    if min_pitch < rules["min_center_spacing_um"] - dbu / 2:
        raise ValueError(f"Ground bump pitch {min_pitch} um is below specification")
    return {
        "registered_bump_pairs": len(xy),
        "registered_ubm_pairs": len(xy),
        "carrier_ubm_on_perimeter_ground": True,
        "bump_diameter_um": rules["diameter_um"],
        "ubm_diameter_um": rules["ubm_diameter_um"],
        "minimum_measured_center_spacing_um": round(min_pitch, 6),
        "minimum_required_center_spacing_um": rules["min_center_spacing_um"],
        "minimum_measured_ubm_edge_clearance_um": edge_clearances,
        "minimum_required_edge_clearance_um": rules["edge_clearance_um"],
    }
