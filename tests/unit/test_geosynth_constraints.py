import pytest
from shapely.affinity import translate
from shapely.geometry import box

from edaq.layout._geosynth_constraints import ConstraintError, propagate_constraints


def track(y, **metadata):
    return {"points_m": [(0, y), (10, y)], "width": 0.4, "gap": 0.3, "radius": 2, **metadata}


def check(routes, **options):
    return propagate_constraints(routes, bounds=(-3, -3, 20, 20), min_space=0.25, **options)


def test_follows_propagates_through_multiple_levels_and_keeps_inputs():
    pad = box(12, -0.5, 13, 0.5)
    routes = {
        "pad": {"geometry": pad},
        "bias": track(0, follows="pad", template="north", symmetry="left"),
        "readout": track(3, follows="bias", template="north", symmetry="left"),
    }
    new, report = check(routes, changes={"pad": {"geometry": translate(pad, yoff=2)}})
    assert new["readout"]["points_m"] == [(0, 5), (10, 5)]
    assert routes["bias"]["points_m"] == [(0, 0), (10, 0)]
    assert report["dependency_edges"] == [["bias", "readout"], ["pad", "bias"]]
    assert [v["component"] for v in report["changes"]] == ["pad", "bias", "readout"]
    assert report["changes"][-1]["source"] == "bias"
    assert report["critical_samples"]["template"] == ["bias", "readout"]
    assert report["critical_samples"]["symmetry"] == ["bias"]
    assert report["geometry_passed"]


def test_refinement_rechecks_new_neighbours_without_losing_unrelated_violations():
    routes = {"a": track(0), "b": track(1.2), "c": track(5), "d": track(10)}
    obstacles = {"keepout": box(1, 10.1, 2, 10.2)}

    # First move introduces a collision with a different, previously clean net.
    def refine(name, record, issues, all_records):
        y = record["points_m"][0][1]
        if name == "a":
            return {"points_m": track(4.5 if y == 0 else 7)["points_m"]}
        if name == "d":
            return {"points_m": track(14)["points_m"]}

    updated, report = check(routes, obstacles=obstacles, refine=refine)
    assert updated["a"]["points_m"][0][1] == 7
    assert updated["d"]["points_m"][0][1] == 14
    assert report["checked_components"] == [["a", "b", "c", "d"], ["a"], ["a"], ["d"]]
    assert routes["a"]["points_m"] == [(0, 0), (10, 0)]


def test_rounding_checks_both_material_added_and_removed_at_corner():
    route = {"line": track(0, points_m=[(0, 0), (10, 0), (10, 10)])}
    # Midpoint of the radius-two arc is (9.414, 0.586). A narrow CPW
    # isolates the two footprints for a meaningful regression.
    route["line"].update(width=0.08, gap=0.01)
    with pytest.raises(ConstraintError, match="obstacle_spacing"):
        check(route, obstacles={"post": box(9.4, 0.57, 9.43, 0.60)})
    _, report = check(route, obstacles={"post": box(9.96, -0.03, 10.03, 0.03)})
    assert report["geometry_passed"]


def test_envelope_spacing_and_die_edges():
    with pytest.raises(ConstraintError) as failure:
        check({"wire": track(0), "other": track(1.2)})
    issue = failure.value.report["violations"][0]
    assert issue["rule"] == "component_spacing"
    assert issue["distance_m"] == pytest.approx(0.2)
    assert check({"wire": track(0), "other": track(1.25)})[1]["geometry_passed"]
    with pytest.raises(ConstraintError, match="die_bounds"):
        check({"wire": track(-2.6)})


def test_nonconvergent_cycle_explicitly_fails_and_keeps_original_geometry():
    routes = {"x": track(0, follows="y"), "y": track(3, follows="x")}
    with pytest.raises(ConstraintError, match="convergence") as failure:
        check(routes, changes={"x": {"points_m": [(0, 0.1), (10, 0.1)]}}, max_changes=5)
    assert len(failure.value.report["changes"]) == 5
    assert routes["x"]["points_m"][0][1] == 0


def test_epsilon_only_suppresses_dependency_deltas():
    routes = {"x": track(0), "y": track(3)}
    links = {"x": {"y": lambda before, after, child: {"width": child["width"] + 1e-14}}}
    new, report = check(routes, changes={"x": {"width": 0.41}}, dependencies=links)
    assert new["y"]["width"] == routes["y"]["width"]
    assert len(report["changes"]) == 1


@pytest.mark.parametrize(
    "invalid",
    [
        {"points_m": [(0, 0), (10, 0), (9.95, 0.01)]},
        {"points_m": [(0, 0), (10, 10), (0, 10), (10, 0)]},
        {"width": 0},
        {"points_m": [(0, 0), (10, 0), (10, 8), (-5, 8), (-5, 0.1), (5, 0.1)]},
        {"points_m": [(0, 0), (0, 0)]},
    ],
)
def test_invalid_route_geometry_reports_label_and_reason(invalid):
    with pytest.raises(ConstraintError, match="geometry") as failure:
        check({"drive_A": track(0, **invalid)})
    assert failure.value.report["violations"][0]["components"] == ["drive_A"]


def test_nonfinite_revision_cannot_be_silently_suppressed():
    with pytest.raises(ConstraintError, match="geometry"):
        check({"drive_A": track(0)}, changes={"drive_A": {"width": float("nan")}})
