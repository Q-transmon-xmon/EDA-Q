"""Physical ordering, spacing and capacity of the shared package planner."""

import math

import pytest
from shapely.geometry import LineString

from edaq.elements.qf36_geometry import rounded_path
from edaq.layout.perimeter import plan_perimeter_fanout


def exits(left=42, right=42, radius=50e-6):
    return [
        {
            "name": f"{side}_{i}",
            "side": side,
            "position": (sign * 13e-3, (i - (count - 1) / 2) * 150e-6),
            "width": 10e-6,
            "gap": 6e-6,
            "radius": radius,
        }
        for side, sign, count in (("left", -1, left), ("right", 1, right))
        for i in range(count)
    ]


@pytest.mark.parametrize("left,right", [(3, 3), (42, 42), (110, 110), (4, 2), (17, 16)])
def test_four_edge_balance_actual_envelope_clearance_and_normals(left, right):
    inputs = exits(left, right)
    plan = plan_perimeter_fanout(inputs, min_space=6e-6)
    counts = plan["side_counts"]
    assert len(counts) == 4
    assert max(counts.values()) - min(counts.values()) <= 1
    assert len(plan["ports"]) == left + right
    lines = []
    for e in inputs:
        record = plan["ports"][e["name"]]
        points = rounded_path(record["points_m"], e["radius"])
        assert points[0] == e["position"]
        assert points[-1] == record["position"]
        a, b = points[-2:]
        outward = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        assert abs((outward - record["direction"]) % 360 - 180) < 1e-6
        lines.append(LineString(points).buffer(11e-6, cap_style=2))
    # Independent pairwise full CPW envelope test (not just centreline crossing).
    assert all(a.distance(b) >= 6e-6 - 2e-9 for i, a in enumerate(lines) for b in lines[i + 1 :])
    assert plan == plan_perimeter_fanout(list(reversed(inputs)), min_space=6e-6)
    assert_edge_spread(plan)


def assert_edge_spread(plan):
    width, height = plan["required_size_m"]
    for edge in ("left", "right", "top", "bottom"):
        axis = 1 if edge in {"left", "right"} else 0
        coordinates = sorted(
            r["position"][axis] for r in plan["ports"].values() if r["side"] == edge
        )
        if len(coordinates) < 2:
            continue
        half_span = (height if axis else width) / 2 - plan["edge_corner_keepout_m"]
        assert coordinates[0] == pytest.approx(-half_span)
        assert coordinates[-1] == pytest.approx(half_span)
        pitch = 2 * half_span / (len(coordinates) - 1)
        assert all(
            b - a == pytest.approx(pitch)
            for a, b in zip(coordinates, coordinates[1:], strict=False)
        )
        assert pitch >= plan["pad_pitch_m"]


def test_uniform_spread_uses_actual_large_carrier_footprint():
    plan = plan_perimeter_fanout(exits(), minimum_die_size=(80e-3, 60e-3))
    assert plan["required_size_m"] == pytest.approx((80e-3, 60e-3))
    assert_edge_spread(plan)
    assert min(plan["edge_pitch_m"].values()) > 2e-3


def test_invalid_or_crowded_exits_fail_explicitly():
    with pytest.raises(ValueError, match="pitch"):
        plan_perimeter_fanout(exits(), pad_pitch=10e-6)
    with pytest.raises(ValueError, match="ground web"):
        points = exits(3, 3)
        points[1]["position"] = (points[0]["position"][0], points[0]["position"][1] + 1e-6)
        plan_perimeter_fanout(points)
    with pytest.raises(ValueError, match="both sides"):
        plan_perimeter_fanout(exits(3, 0))
    with pytest.raises(ValueError, match="finite"):
        plan_perimeter_fanout(exits(), pad_pitch=float("nan"))
