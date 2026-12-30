"""Geometric ground-contact reservations, independent of a bonding process.

The disks are placement envelopes only. No bump, UBM, via or process layer is
invented. A qualified bonding adapter must turn these reservations into actual
geometry and validate the RF return network before fabrication or EM release.
"""

import math
from typing import Any

import klayout.db as kdb
from shapely.geometry import Point, box

from edaq.interfaces.analysis import content_revision
from edaq.pdk.qfoundry import to_region, to_shapely


def ground_regions(design, rows):
    grounds, boundaries, signals = {}, {}, {}
    for chip, spec in design.chips.items():
        width, height = spec["size"]
        boundaries[chip] = to_region(box(-width / 2, -height / 2, width / 2, height / 2))
        cut, metal = kdb.Region(), kdb.Region()
        for group in rows.values():
            for row in group:
                if row["chip"] != chip or row["helper"]:
                    continue
                if row["subtract"]:
                    cut += to_region(row["geometry"])
                else:
                    metal += to_region(row["geometry"])
        grounds[chip] = (boundaries[chip] - cut).merged()
        signals[chip] = metal.merged()
    return grounds, boundaries, signals


def ground_source_revision(design, rows):
    return content_revision(
        {
            "chips": design.chips,
            "geometry": [
                {
                    "component": name,
                    "chip": r["chip"],
                    "layer": r["layer"],
                    "subtract": r["subtract"],
                    "wkb": r["geometry"].wkb_hex,
                }
                for name, group in rows.items()
                for r in group
                if not r["helper"]
            ],
        }
    )


def _pieces(region):
    return sorted(region.each(), key=lambda p: (p.bbox().left, p.bbox().bottom, p.area()))


def plan_ground_contacts(design, rows, *, envelope_radius=40e-6, clearance=20e-6, redundancy=2):
    """Reserve redundant contacts for every main-die ground island.

    The provisional envelope is an explicit layout budget, not a foundry bump
    diameter. Both projected footprints must fit real ground metal and avoid
    every signal conductor. Reservations do not modify either die's geometry.
    """
    if (
        not all(math.isfinite(v) and v > 0 for v in (envelope_radius, clearance))
        or not isinstance(redundancy, int)
        or redundancy < 2
    ):
        raise ValueError(
            "Ground contact reservations require positive dimensions and redundancy >= 2"
        )
    grounds, _, signals = ground_regions(design, rows)
    if set(grounds) != {"main", "carrier"}:
        raise ValueError("Metal ground contact planner requires main and carrier dies")
    contacts: list[dict[str, object]] = []
    errors: list[str] = []
    margin = math.ceil((envelope_radius + clearance) / 1e-9) + 2
    carrier = grounds["carrier"]
    for i, piece in enumerate(_pieces(grounds["main"])):
        usable = (kdb.Region(piece) & carrier) - signals["main"] - signals["carrier"]
        safe = usable.merged().sized(-margin)
        for _ in range(redundancy):
            if safe.is_empty():
                errors.append(
                    f"main ground region {i}: insufficient space for redundant contact envelopes"
                )
                break
            point = to_shapely(safe).representative_point()
            xy = tuple(round(v / 1e-9) * 1e-9 for v in (point.x, point.y))
            contacts.append(
                {
                    "name": f"G{len(contacts):03d}",
                    "position_m": xy,
                    "chips": ["main", "carrier"],
                    "main_region": i,
                    "reserved_radius_m": envelope_radius,
                }
            )
            safe -= to_region(Point(xy).buffer(2 * envelope_radius + clearance + 2e-9))
    return {
        "schema_version": 1,
        "status": "geometric_reservations_only",
        "source_revision": ground_source_revision(design, rows),
        "policy": {
            "reserved_radius_m": envelope_radius,
            "clearance_m": clearance,
            "minimum_contacts_per_region": redundancy,
            "source": "provisional layout budget; requires explicit bonding process",
        },
        "contacts": contacts,
        "planning_errors": errors,
        "physical_contacts_created": False,
        "bonding_qualified": False,
    }


def verify_ground_contacts(design, rows, plan, *, grounds=None, signals=None):
    """Check reservations against current ground/signal geometry and all islands."""
    if grounds is None or signals is None:
        grounds, _, signals = ground_regions(design, rows)
    errors = list(plan.get("planning_errors", []))
    if plan.get("source_revision") != ground_source_revision(design, rows):
        errors.append("ground contact plan belongs to another geometry revision")
    clearance = plan["policy"]["clearance_m"]
    pieces = {chip: [kdb.Region(p) for p in _pieces(region)] for chip, region in grounds.items()}
    counts = {chip: [0] * len(regions) for chip, regions in pieces.items()}
    edges: list[tuple[tuple[str, int], tuple[str, int]]] = []
    disks: list[Any] = []
    names = set()
    for contact in plan["contacts"]:
        name = contact["name"]
        if name in names:
            errors.append("duplicate ground contact reservation name")
        names.add(name)
        radius = contact["reserved_radius_m"]
        if not math.isfinite(radius) or radius <= 0:
            errors.append(f"{name}: invalid ground contact envelope")
            continue
        footprint = to_region(Point(contact["position_m"]).buffer(radius + clearance))
        touched = []
        for chip in ("main", "carrier"):
            hits = [i for i, region in enumerate(pieces[chip]) if (footprint - region).is_empty()]
            if len(hits) != 1 or not (footprint & signals[chip]).is_empty():
                errors.append(
                    f"{name}: reserved envelope misses ground or touches {chip} signal metal"
                )
            else:
                counts[chip][hits[0]] += 1
                touched.append((chip, hits[0]))
        if len(touched) == 2:
            edges.append((touched[0], touched[1]))
        disk = Point(contact["position_m"]).buffer(radius)
        if any(disk.distance(other) < clearance - 2e-9 for other in disks):
            errors.append(f"{name}: overlapping ground contact envelopes")
        disks.append(disk)
    required = plan["policy"]["minimum_contacts_per_region"]
    for chip, values in counts.items():
        for i, count in enumerate(values):
            if count < required:
                errors.append(
                    f"{chip} ground region {i}: only {count}/{required} reserved contacts"
                )
    nodes = {(chip, i) for chip, regions in pieces.items() for i in range(len(regions))}
    reached = {next(iter(nodes))} if nodes else set()
    while True:
        expanded = (
            reached | {b for a, b in edges if a in reached} | {a for a, b in edges if b in reached}
        )
        if expanded == reached:
            break
        reached = expanded
    if reached != nodes:
        errors.append("reserved ground contacts do not connect the projected island graph")
    return {
        "errors": errors,
        "geometry_passed": not errors,
        "reserved_contact_pairs": len(plan["contacts"]),
        "region_contact_counts": counts,
        "projected_ground_graph_connected": reached == nodes,
        "physical_contacts_created": False,
        "bonding_qualified": False,
    }
