"""GeoSynth planar control routing for EDA-Q. All public lengths are in metres."""

import math
from collections import Counter, defaultdict, deque
from dataclasses import asdict

from shapely.geometry import box
from shapely.ops import unary_union

from ._geosynth_constraints import ConstraintError, propagate_constraints
from ._geosynth_templates import (
    Pad,
    RoutingFailure,
    Target,
    allocate_pads,
    assign_components,
    synthesize_routes,
)
from .perimeter import _clean


def plan_geosynth(
    targets,
    bounds,
    *,
    width,
    gap,
    radius,
    min_space,
    pad_pitch,
    corner_clearance,
    grid_step,
    obstacles=None,
    pad_stub=None,
    pads=None,
    centerline_clearance=None,
    lane_spacing=None,
):
    """Route one plane with balanced edge pads and validate fixed-radius physical CPWs.

    Each target supplies name, point (x,y), and row. Optional kind='transmission'
    denotes one feedline end, block groups similar controls, reference=True
    selects its representative, and access fixes the last segment to the terminal.
    Supply both ends of each two-port feedline. For a fixed package, pads must
    specify name, edge, index, point and target for each port. Fixed pad maps
    replace allocation and correspondence. pad_pitch and corner_clearance apply
    to automatically allocated pads. centerline_clearance can increase the
    search separation, and lane_spacing sets the template pitch.
    bounds is (xmin,ymin,xmax,ymax). obstacles maps names to physical keepout
    polygons. By default a straight inward lead of two bend radii fixes the
    pad tangent. Returns pad assignments, per-target routes, and the GCP report.
    Infeasible searches and physical violations raise ValueError.
    """
    if not all(math.isfinite(v) and v > 0 for v in (width, gap, radius, min_space)):
        raise ValueError("CPW dimensions and minimum spacing must be finite and positive")
    terminals = [Target(**t) for t in targets]
    obstacles = obstacles or {}
    if pads is None:
        pads = allocate_pads(
            len(terminals), bounds, min_spacing=pad_pitch, corner_clearance=corner_clearance
        )
        assignment = assign_components(pads, terminals)
    else:
        pins = list(pads)
        by_name = {t.name: t for t in terminals}
        if (
            len(pins) != len(terminals)
            or {p["target"] for p in pins} != by_name.keys()
            or len(by_name) != len(terminals)
        ):
            raise ValueError("Fixed pad assignment must cover each target exactly once")
        assignment = {p["name"]: by_name[p["target"]] for p in pins}
        pads = tuple(Pad(p["name"], p["edge"], p["index"], tuple(p["point"])) for p in pins)
    clearance = width + 2 * gap + min_space
    if centerline_clearance is not None:
        if not math.isfinite(centerline_clearance) or centerline_clearance < clearance:
            raise ValueError("Requested centerline clearance is below the physical CPW spacing")
        clearance = centerline_clearance
    routes = synthesize_routes(
        pads,
        assignment,
        bounds,
        obstacles=obstacles.values(),
        clearance=clearance,
        grid_step=grid_step,
        lane_spacing=max(grid_step, clearance) if lane_spacing is None else lane_spacing,
        radius=radius,
        pad_stub=2 * radius if pad_stub is None else pad_stub,
    )
    records = {
        r.target: dict(
            points_m=_clean(r.points),
            width=width,
            gap=gap,
            radius=radius,
            template=r.block,
            pad=r.pad,
            method=r.method,
            reference=r.reference,
        )
        for r in routes
    }
    records, report = propagate_constraints(
        records, bounds=bounds, min_space=min_space, obstacles=obstacles
    )
    return {
        "pads": [dict(asdict(p), target=assignment[p.name].name) for p in pads],
        "routes": records,
        "constraints": report,
    }


def _synthesize_controls(design, plan):
    """Resolve each ordered row block between its package escapes and device terminals.

    The shared array model supplies readout meanders, bus taps and feasible
    control corridors. A completed block replaces its guide geometry only when
    the fixed-radius envelopes pass with every other occupied corridor in place.
    """
    rules = design.pdk.technology.rules
    groups = defaultdict(list)
    for row in plan:
        groups[row["bank"], row["band_y_um"]].append(design.get_component(row["route"]))
    polygons = design.geometry.polygons
    carrier = polygons[(polygons["chip"] == "carrier") & polygons["subtract"]]
    occupied = {
        key: unary_union(frame.geometry.tolist())
        for key, frame in carrier.groupby("component_name")
    }
    methods: Counter[str] = Counter()
    details = {}
    pending = deque(sorted(groups.items()))
    while pending:
        (side, row_y), members = pending.popleft()
        members.sort(key=lambda item: item.points[0][1])
        edge = "left" if side < 0 else "right"
        pads = [Pad(item.name, edge, i, tuple(item.points[0])) for i, item in enumerate(members)]
        targets = {
            item.name: Target(
                item.name, tuple(item.points[-1]), row_y, access=tuple(item.points[-2])
            )
            for item in members
        }
        # Search in the control band with one pitch of vertical headroom.
        xs, ys = zip(*(pt for item in members for pt in item.points), strict=True)
        step = max(120e-6, 2 * max(item.radius for item in members))
        bounds = (min(xs) - step, min(ys) - step, max(xs) + step, max(ys) + step)
        window = box(*bounds).buffer(step)
        fixed = {k: v for k, v in occupied.items() if k not in targets and window.intersects(v)}
        clearance = max(item.width + 2 * item.gap for item in members) + rules.min_space
        records = {
            item.name: dict(
                points_m=item.points,
                width=item.width,
                gap=item.gap,
                radius=item.radius,
                template=f"{edge}/{row_y}",
            )
            for item in members
        }
        try:
            routes = synthesize_routes(
                pads,
                targets,
                bounds,
                obstacles=fixed.values(),
                clearance=clearance,
                grid_step=step,
                lane_spacing=design.metadata["routing_plan"]["lane_pitch_um"] * 1e-6,
                pad_stub=step,
                radius=max(item.radius for item in members),
                max_nodes=4000,
            )
            changes = {r.target: {"points_m": _clean(r.points)} for r in routes}
            # Expand the centreline window for the physical CPW envelopes.
            solved, check = propagate_constraints(
                records, bounds=window, min_space=rules.min_space, changes=changes, obstacles=fixed
            )
            for item in members:
                item.update_options(points=solved[item.name]["points_m"])
            local = design.geometry.polygons
            local = local[local["subtract"] & local.component_name.isin(targets)]
            physical = {
                k: unary_union(f.geometry.tolist()) for k, f in local.groupby("component_name")
            }
            footprints = {k: {"geometry": g} for k, g in physical.items()}
            if physical.keys() != targets.keys():
                raise ValueError("GeoSynth route adapter must publish every carrier CPW envelope")
            # Physical polygons also include the launcher beyond the interior search window.
            extent = unary_union([window, *physical.values()]).envelope
            other = {k: v for k, v in occupied.items() if k not in targets}
            propagate_constraints(
                footprints, bounds=extent, min_space=rules.min_space, obstacles=other
            )
            occupied.update(physical)
            for route in routes:
                methods[route.method] += 1
                details[route.target] = {
                    "method": route.method,
                    "reference": route.reference,
                    "geometry_revised": any(
                        c["component"] == route.target for c in check["changes"]
                    ),
                }
        except (RoutingFailure, ConstraintError) as exc:
            for item in members:
                if item.points != records[item.name]["points_m"]:
                    item.update_options(points=records[item.name]["points_m"])
            if len(members) > 1:
                # A blocked neighbour need not discard the rest of the bundle.
                mid = len(members) // 2
                pending.appendleft(((side, row_y), members[mid:]))
                pending.appendleft(((side, row_y), members[:mid]))
            else:
                methods["ordered_corridor"] += 1
                details[members[0].name] = {"method": "ordered_corridor", "reason": str(exc)}
    design.metadata["geosynth"] = {"methods": dict(methods), "controls": details}
