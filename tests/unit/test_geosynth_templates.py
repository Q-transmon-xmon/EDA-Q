from collections import Counter
from itertools import combinations
from math import dist

import pytest
from shapely.geometry import LineString, box

from edaq.elements.qf36_geometry import rounded_path
from edaq.layout._geosynth_templates import (
    Pad,
    RoutingFailure,
    Target,
    allocate_pads,
    assign_components,
    synthesize_routes,
)


def test_ala_case_study_and_capacity():
    pads = allocate_pads(231, (-16000, -16000, 16000, 16000), min_spacing=420, corner_clearance=800)
    assert sorted(Counter(p.edge for p in pads).values()) == [57, 58, 58, 58]
    assert min(dist(p.point, q.point) for p, q in combinations(pads, 2)) >= 420
    with pytest.raises(ValueError, match="capacity"):
        allocate_pads(231, (0, 0, 100, 100), min_spacing=20, corner_clearance=10)


def test_scc_assigns_outer_pads_to_distant_rows_and_alternates_odd_rows():
    pads = allocate_pads(24, (0, 0, 100, 100), min_spacing=5, corner_clearance=8)
    targets = [
        Target(f"r{row}x{x}", (25 + x * 22, 10 + row * 10), row)
        for row in range(8)
        for x in range(3)
    ]
    assignments = assign_components(pads, targets)
    assert set(assignments.values()) == set(targets)
    assert assignments["top_0"].row == assignments["top_5"].row == 6
    assert assignments["bottom_0"].row == assignments["bottom_5"].row == 1
    left_counts = Counter(assignments[p.name].row for p in pads if p.edge == "left")
    assert [left_counts[r] for r in (5, 4, 3, 2)] == [2, 1, 2, 1]


def test_scc_readout_terminals_receive_extreme_slots():
    pads = tuple(Pad(f"p{i}", "top", i, (i, 10)) for i in range(4))
    targets = [
        Target(f"q{i}", (i, 1), 0, "readout" if i in {1, 2} else "control") for i in range(4)
    ]
    assignments = assign_components(pads, targets)
    assert assignments["p0"].name == "q1"
    assert assignments["p3"].name == "q2"


@pytest.mark.parametrize("radius", [0, 1])
def test_trs_uses_reference_partitions_and_fallback_with_checked_clearance(radius):
    obstacle = box(30, 33, 45, 65)
    pads = tuple(Pad(f"p{i}", "top", i, (15 + i * 5, 100)) for i in range(3))
    assignments = {p.name: Target("t" + p.name, (p.point[0] + 38, 10), 0) for p in pads}
    routes = synthesize_routes(
        pads,
        assignments,
        (0, 0, 100, 100),
        obstacles=[obstacle],
        clearance=0.8,
        grid_step=2,
        lane_spacing=4,
        pad_stub=2,
        radius=radius,
    )
    assert [r.method for r in routes] == ["fallback_astar", "reference_astar", "bisector_template"]
    for route, pad in zip(routes, pads, strict=True):
        assert route.reference == "p1"
        assert route.points[:2] == (pad.point, (pad.point[0], 98))
        assert route.points[-1] == assignments[pad.name].point
        assert LineString(route.points).distance(obstacle) >= 0.8
    assert all(
        LineString(a.points).distance(LineString(b.points)) >= 0.8
        for a, b in combinations(routes, 2)
    )
    if radius:
        sampled = [LineString(rounded_path(r.points, radius)) for r in routes]
        assert all(line.distance(obstacle) >= 0.8 for line in sampled)
        assert all(a.distance(b) >= 0.8 for a, b in combinations(sampled, 2))


def test_trs_bend_radius_cannot_consume_a_port_tangent():
    pad = Pad("p", "top", 0, (5, 10))
    target = Target("q", (9.5, 9), 0)
    with pytest.raises(RoutingFailure, match="bend radius"):
        synthesize_routes(
            [pad],
            {"p": target},
            (0, 0, 10, 10),
            clearance=0.2,
            grid_step=1,
            lane_spacing=1,
            pad_stub=1,
            radius=5,
        )


def test_trs_accepts_exact_spacing_and_a_prescribed_reference():
    pads = [Pad(f"p{i}", "top", i, (i + 2, 10)) for i in range(3)]
    targets = {
        p.name: Target(f"q{p.index}", (p.point[0], 2), 0, reference=p.index == 0) for p in pads
    }
    routes = synthesize_routes(
        pads, targets, (0, 0, 10, 10), clearance=1, grid_step=1, lane_spacing=1
    )
    assert [r.method for r in routes] == [
        "reference_astar",
        "straight_template",
        "straight_template",
    ]
    assert {r.reference for r in routes} == {"p0"}


def test_trs_validates_fixed_access_and_reports_unroutable_endpoint():
    pad = Pad("p", "right", 0, (10, 5))
    target = Target("q", (2, 2), 0, access=(2, 4))
    kwargs = dict(clearance=0.2, grid_step=1, lane_spacing=1)
    (route,) = synthesize_routes([pad], {"p": target}, (0, 0, 10, 10), **kwargs)
    assert route.points[-2:] == (target.access, target.point)
    with pytest.raises(RoutingFailure) as error:
        synthesize_routes(
            [pad], {"p": target}, (0, 0, 10, 10), obstacles=[box(1, 2.5, 3, 3)], **kwargs
        )
    assert (error.value.pad, error.value.target) == ("p", "q")
