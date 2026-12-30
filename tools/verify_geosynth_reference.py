"""Reproduce the six Fig. 3 routes using the trusted Tianyan paper archive.

Run with the v4 Python environment. The original implementation, obstacle polygons,
notebook, and golden results are read from the adjacent tianyan_v5.3.0 checkout.
"""

import argparse
import hashlib
import importlib
import json
import os
import pickle
import sys
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

import gdstk
import matplotlib
import numpy as np
from shapely import STRtree
from shapely.affinity import scale
from shapely.geometry import LineString, Polygon, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402

ARCHIVE = ROOT.parent / "tianyan_v5.3.0" / "156自研版图"
NOTEBOOK = "(20250709)156qubit_new_v2-论文用.ipynb"
GDS = "our_new_design_156qubit_v2_paper.gds"
OBSTACLES = "obstacles_paper.pkl"
NETS = tuple(f"q{i}" for i in range(144, 150))
CLEARANCE = 60.0
PORT_WINDOW = 75.0


@contextmanager
def temporary_workdir():
    """Isolate the historical router's relative output files."""
    previous = Path.cwd()
    with TemporaryDirectory() as work:
        os.chdir(work)
        try:
            yield
        finally:
            os.chdir(previous)


def build_ports(notebook):
    # Notebook cells 2, 6, 9. The 12×13 array has 2000 µm pitch and 8000 µm margin.
    chip = SimpleNamespace(start_pos=(-8000, -8000), end_pos=(30000, 32000))
    gds = SimpleNamespace(chips=SimpleNamespace(chip0=chip))
    design = SimpleNamespace(gds=gds)
    scope = {"design": design}
    for cell in (15, 22):
        exec("".join(notebook["cells"][cell]["source"]), scope)
    pins = scope["pin_options"]
    # Cell 16 names the upper pads in increasing x order.
    gds.pins = SimpleNamespace(
        options={
            f"top_pin_{i}": SimpleNamespace(pos=p) for i, p in enumerate(scope["pin_upper_list"])
        }
    )
    # TransmonBenzheng.control_pins are (x,y-400) and (x,y).
    gds.qubits = SimpleNamespace(
        options={
            name: SimpleNamespace(control_pins=[(i * 2000, 23600), (i * 2000, 24000)])
            for i, name in enumerate(NETS)
        }
    )
    return design, pins


def generate_routes(router, archive, design, pins, records):
    polys = router.extract_polygons_from_obstacles(records)
    key = router.find_pin_by_name(pins, qname=NETS[0])
    start = design.gds.pins.options[key].pos
    ends = design.gds.qubits.options[NETS[0]].control_pins
    # The historical A* bounds every visited grid node to a 4000 µm margin.
    # An additional 300 µm covers its largest grid cell and both polygon buffers.
    window = box(
        min(start[0], ends[0][0]) - 4300,
        min(start[1] - 200, ends[0][1]) - 4300,
        max(start[0], ends[0][0]) + 4300,
        max(start[1], ends[0][1]) + 4300,
    )
    near = [p for p in polys if window.intersects(Polygon(p).envelope)]
    expanded = [router.improved_expand_polygon(p, CLEARANCE) for p in near]
    raw = router.improved_route_with_obstacles(expanded, start, NETS[0], ends, 10)
    if not raw:
        raise RuntimeError("The archived search failed to connect q144.")
    # Notebook cell 35 smooths the interior from pad escape to qubit approach.
    trimmed = router.smooth_path(raw[1:-1], polys, CLEARANCE)
    valid, _, _ = router.check_path_clearance(trimmed, polys, CLEARANCE)
    smoothed = [raw[0], *trimmed, raw[-1]] if valid else raw
    with temporary_workdir():
        with Path("routingpathsimplify_paper.pkl").open("wb") as stream:
            pickle.dump({f"{NETS[0]}_{key}": smoothed}, stream)
        routes = router.improved_template_routing_for_qubits(
            design, pins, NETS[0], NETS[1:], str(archive / OBSTACLES), CLEARANCE
        )
    if set(routes) != set(NETS):
        raise RuntimeError(f"Incomplete template routing. Returned {list(routes)}.")
    return raw, routes, len(near)


def archive_polygons(records):
    obstacles = []
    for record in records:
        polygon = Polygon(record["points"])
        if not polygon.is_valid:
            polygon = polygon.buffer(0)
        if polygon.is_empty:
            raise ValueError("Empty obstacle in paper archive")
        obstacles.append(polygon)
    return obstacles


def measure_routes(records, routes):
    obstacles = archive_polygons(records)
    tree = STRtree(obstacles)
    measurements = {}
    for name, points in routes.items():
        full = LineString(points)
        interior = LineString(points[1:-1])
        distance = interior.distance(obstacles[tree.nearest(interior)])
        measurements[name] = {
            "points": len(points),
            "length_um": full.length,
            "full_obstacle_clearance_um": full.distance(obstacles[tree.nearest(full)]),
            "between_ports_obstacle_clearance_um": distance,
            "between_ports_pass_60_um": bool(distance >= CLEARANCE),
        }
    pair_gaps = {
        f"{left}/{right}": LineString(routes[left]).distance(LineString(routes[right]))
        for left, right in combinations(routes, 2)
    }
    return measurements, pair_gaps


def v4_fixture(design, pins, original):
    pads, targets, ports = [], [], {}
    opened = list(original)
    tree = STRtree(original)
    for pin in pins:
        name = pin["qname"]
        if name not in NETS:
            continue
        pad = design.gds.pins.options[pin["name"]].pos
        access, end = design.gds.qubits.options[name].control_pins
        pads.append(
            dict(
                name=pin["name"],
                edge="top",
                index=int(pin["name"].split("_")[-1]),
                point=tuple(v * 1e-6 for v in pad),
                target=name,
            )
        )
        targets.append(
            dict(
                name=name,
                point=tuple(v * 1e-6 for v in end),
                row=12,
                access=tuple(v * 1e-6 for v in access),
                block="fig3_q144_q149",
                reference=name == "q144",
            )
        )
        ports[name] = []
        for side, stub in [
            ("launch", [pad, (pad[0], pad[1] - 200)]),
            ("device", [access, end]),
        ]:
            line = LineString(stub)
            # The archived launch slot is 2.5 µm from its launch centre; the device
            # contact intersects its stub. Both are unique within 71 µm of that stub.
            indices = tree.query(line, predicate="dwithin", distance=71)
            if len(indices) != 1:
                raise ValueError(f"{name}: ambiguous {side} access in the archived polygons")
            index = int(indices[0])
            # Only clip this terminal's own polygon, within 75 µm of the fixed segment.
            opened[index] = original[index].difference(line.buffer(PORT_WINDOW))
            ports[name].append(
                {
                    "side": side,
                    "obstacle_index": index,
                    "stub_um": stub,
                    "window_intersection_area_um2": original[index].area - opened[index].area,
                }
            )
    return pads, targets, ports, opened


def compare_v4(design, pins, obstacle_records, golden):
    from edaq.elements.qf36_geometry import rounded_path
    from edaq.layout import plan_geosynth

    original = archive_polygons(obstacle_records)
    pads, targets, ports, opened = v4_fixture(design, pins, original)
    bounds = (-8000, -8000, 30000, 32000)
    # ControlLineCircle2412 defines 5 µm signal width, 3 µm slot and 16 µm main bend.
    width, gap, radius = 5, 3, 16
    start = perf_counter()
    plan = plan_geosynth(
        targets,
        tuple(x * 1e-6 for x in bounds),
        pads=pads,
        width=width * 1e-6,
        gap=gap * 1e-6,
        radius=radius * 1e-6,
        min_space=CLEARANCE * 1e-6,
        grid_step=100e-6,
        lane_spacing=150e-6,
        pad_stub=200e-6,
        pad_pitch=600e-6,
        corner_clearance=800e-6,
        obstacles={
            str(i): scale(p, xfact=1e-6, yfact=1e-6, origin=(0, 0)) for i, p in enumerate(opened)
        },
    )
    elapsed = perf_counter() - start
    tree = STRtree(original)
    shapes, metrics = {}, {}
    for name, route in plan["routes"].items():
        points = [(x * 1e6, y * 1e6) for x, y in route["points_m"]]
        rounded = LineString(rounded_path(points, radius))
        footprint = rounded.buffer(width / 2 + gap, cap_style="flat", join_style="mitre")
        shapes[name] = footprint
        own = original.copy()
        for port in ports[name]:
            index = port["obstacle_index"]
            own[index] = opened[index]
        own_tree = STRtree(own)
        matched = np.shape(points) == np.shape(golden[name]) and np.allclose(
            points, golden[name], atol=1e-8, rtol=0
        )
        metrics[name] = {
            "points_um": points,
            "method": route["method"],
            "reference_pad": route["reference"],
            "historical_vertices_match_within_1e-8_um": bool(matched),
            "matches_archived_endpoints": bool(
                np.allclose(
                    [points[0], points[-1]], [golden[name][0], golden[name][-1]], atol=1e-8, rtol=0
                )
            ),
            "historical_polyline_hausdorff_distance_um": LineString(points).hausdorff_distance(
                LineString(golden[name])
            ),
            "rounded_length_um": rounded.length,
            "untreated_obstacle_gap_um": footprint.distance(original[tree.nearest(footprint)]),
            "own_ports_open_obstacle_gap_um": footprint.distance(own[own_tree.nearest(footprint)]),
        }
    pairs = {f"{a}/{b}": shapes[a].distance(shapes[b]) for a, b in combinations(shapes, 2)}
    gcp = plan["constraints"]
    return {
        "physical_envelope_passed": gcp["geometry_passed"]
        and min(m["own_ports_open_obstacle_gap_um"] for m in metrics.values()) >= CLEARANCE
        and min(pairs.values()) >= CLEARANCE,
        "elapsed_seconds": elapsed,
        "method_counts": dict(Counter(route["method"] for route in plan["routes"].values())),
        "port_window_radius_um": PORT_WINDOW,
        "port_windows": ports,
        "cpw_width_um": width,
        "cpw_gap_um": gap,
        "bend_radius_um": radius,
        "minimum_physical_spacing_um": CLEARANCE,
        "grid_step_um": 100,
        "lane_spacing_um": 150,
        "input_obstacles": len(original),
        "per_net": metrics,
        "pair_envelope_gap_um": pairs,
        "gcp": gcp,
        "scope": "Six fixed archive terminal pairs. Each net's footprint is additionally checked with all foreign terminal polygons restored. CPW envelopes stop at qubit coordinates, before any device-specific end coil.",
    }


def plot_routes(output, raw, routes, v4, records):
    from matplotlib import pyplot as plt
    from matplotlib.collections import PolyCollection

    fig, axes = plt.subplots(2, 2, figsize=(10, 7), sharex=True, sharey=True, layout="constrained")
    bounds = (-4200, 21500, 10900, 32000)
    window = box(*bounds)
    visible = [r["points"] for r in records if window.intersects(Polygon(r["points"]).envelope)]
    axes = axes.flat
    titles = (
        "Archived A* replay",
        "Line-of-sight smoothing",
        "Archived template replay",
        "EDA-Q v4",
    )
    for ax, title in zip(axes, titles, strict=True):
        ax.add_collection(
            PolyCollection(visible, facecolors="#dce0e3", edgecolors="#a9b0b4", linewidths=0.25)
        )
        ax.set(
            xlim=(bounds[0], bounds[2]),
            ylim=(bounds[1], bounds[3]),
            aspect="equal",
            title=title,
        )
        ax.ticklabel_format(style="plain", useOffset=False)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("y (µm)")
    axes[2].set_ylabel("y (µm)")
    axes[2].set_xlabel("x (µm)")
    axes[3].set_xlabel("x (µm)")
    axes[0].plot(*np.asarray(raw).T, color="#395f80", linewidth=1.1)
    axes[1].plot(*np.asarray(raw).T, color="#738493", linewidth=0.9, linestyle="--")
    axes[1].plot(
        *np.asarray(routes["q144"]).T, color="#a84722", linewidth=1.3, marker=".", markersize=3
    )
    for name, points in routes.items():
        axes[2].plot(*np.asarray(points).T, linewidth=1.05, label=name)
        axes[3].plot(*np.asarray(v4["per_net"][name]["points_um"]).T, linewidth=1.05)
    axes[2].legend(loc="upper left", fontsize=7, ncol=2, frameon=False)
    fig.savefig(output / "figure3.png", dpi=180)
    plt.close(fig)


def run(archive, output):
    archive = archive.resolve()
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    notebook = json.loads((archive / NOTEBOOK).read_bytes())
    design, pins = build_ports(notebook)
    matplotlib.use("Agg")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(archive))
    with (
        (output / "historical_router.log").open("w", encoding="utf-8") as log,
        redirect_stdout(log),
    ):
        router = importlib.import_module("on_routing_new")
        records = router.load_obstacles(str(archive / OBSTACLES))
        start = perf_counter()
        raw, routes, window_count = generate_routes(router, archive, design, pins, records)
        elapsed = perf_counter() - start

    v4 = compare_v4(design, pins, records, routes)

    golden_raw = pickle.loads((archive / "routingpath_paper.pkl").read_bytes())["q144_top_pin_25"]
    raw_match = np.array_equal(raw, golden_raw)
    matches = {
        name: np.array_equal(
            path, pickle.loads((archive / f"route_{name}_template_paper.pkl").read_bytes())
        )
        for name, path in routes.items()
    }
    measurements, pair_gaps = measure_routes(records, routes)
    lib = gdstk.read_gds(str(archive / GDS))
    inputs = [NOTEBOOK, GDS, OBSTACLES, "on_routing_new.py", "routingpath_paper.pkl"]
    inputs.extend(f"route_{name}_template_paper.pkl" for name in NETS)
    report = {
        "paper_doi": "10.1109/TCAD.2026.3663259",
        "archive": archive.name,
        "sha256": {
            name: hashlib.sha256((archive / name).read_bytes()).hexdigest() for name in inputs
        },
        "cold_start": True,
        "routing_seconds_this_run": elapsed,
        "raw_points": len(raw),
        "raw_length_um": LineString(raw).length,
        "raw_exact_coordinate_match": raw_match,
        "template_exact_coordinate_match": matches,
        "archive_launch_pads": len(pins),
        "archive_pad_assignments": {
            role: sum(bool(pin[role]) for pin in pins) for role in ("qname", "cname", "bname")
        },
        "archive_pads_by_side": dict(Counter(pin["name"].split("_")[0] for pin in pins)),
        "paper_reported_launch_pads": 231,
        "obstacles": len(records),
        "a_star_search_window_obstacles": window_count,
        "clearance_requirement_um": CLEARANCE,
        "route_centerline_measurements": measurements,
        "pair_centerline_spacing_um": pair_gaps,
        "archived_gds_polygon_counts": {cell.name: len(cell.polygons) for cell in lib.cells},
        "v4_replay": v4,
        "scope": "Archived Fig. 3 six-net geometry replay. The full chip runtime and measured device results are paper-reported.",
    }
    (output / "reference.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (output / "routes.json").write_text(
        json.dumps({"units": "um", "raw_q144": raw, "routes": routes}, indent=2) + "\n",
        encoding="utf-8",
    )
    plot_routes(output, raw, routes, v4, records)
    if not raw_match or not all(matches.values()):
        raise RuntimeError(
            f"Geometry differs from the archived golden coordinates. See {output / 'reference.json'}."
        )
    if not v4["physical_envelope_passed"] or not all(
        route["matches_archived_endpoints"] for route in v4["per_net"].values()
    ):
        raise RuntimeError(
            f"v4 output failed the independent geometry checks. See {output / 'reference.json'}."
        )
    print(
        f"Matched {len(raw)} archival A* points and {len(routes)} historical polylines. "
        f"v4 geometry passed with {v4['method_counts']}. {output / 'reference.json'}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument(
        "--output", type=Path, default=state_dir(ROOT) / "artifacts" / "geosynth" / "reference"
    )
    args = parser.parse_args()
    run(args.archive, args.output)
