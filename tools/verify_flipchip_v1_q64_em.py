"""Extract and solve the six-terminal Q00 corner window of a Flip-Chip V1 Q64 mask pair."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import klayout.db as k
import numpy as np
from shapely.geometry import Point, Polygon

TERMINALS = {
    "carrier": {"Q00.R": (-130, 65), "Q00.XY": (-130, -135)},
    "qubit": {
        "Q00.A": (0, 62),
        "Q00.B": (0, -62),
        "C00-01.to_Q00": (233, 60),
        "C00-08.to_Q00": (0, 129),
    },
}


def _extract(stage, pdk, output):
    from scpdk.em.extract import window
    from scpdk.io import dump, load

    netlist = load(stage / "layout-data/netlist.json")
    devices = {d["id"]: d for d in netlist["devices"]}
    x, y = (devices["Q00"][key] for key in ("x_um", "y_um"))
    for coupler, neighbor in [("C00-01", "Q01"), ("C00-08", "Q08")]:
        if set(devices[coupler]["neighbors"]) != {"Q00", neighbor}:
            raise ValueError(f"{coupler} does not connect the expected corner devices")
    bounds = [x - 255, y - 160, x + 255, y + 160]
    masks = {die: stage / "masks" / (die + ".gds") for die in TERMINALS}
    stack = load(pdk / "examples/silicon-model.json")
    listing = window(masks, bounds, stack)
    for tag, record in listing["conductors"].items():
        record["terminal"] = tag
    model = window(masks, bounds, stack, listing)
    assigned = set()
    for die, probes in TERMINALS.items():
        layout = k.Layout()
        layout.read(str(masks[die]))

        def region(layer, datatype=0, layout=layout):
            return k.Region(layout.top_cell().begin_shapes_rec(layout.layer(layer, datatype)))

        frame = region(100)
        metal = (frame - region(1)).merged()
        if die == "qubit":
            ground = metal.interacting(region(148, 1))
        else:
            ground = metal.interacting(frame - frame.sized(-1)).transformed(k.Trans(k.Trans.M90))
        for electrode in model["electrodes"]:
            tag = electrode["name"]
            if not tag.startswith(die + "-"):
                continue
            (shape,) = electrode["polygons"]
            poly = Polygon(shape["hull"], shape["holes"])
            matches = [name for name, point in probes.items() if poly.contains(Point(point))]
            if len(matches) > 1:
                raise ValueError(f"{tag}: multiple signal probes on one metal island")
            hit = poly.representative_point()
            point = k.DPoint(x + hit.x, y + hit.y).to_itype(layout.dbu)
            sample = k.Region(k.Box(point.x - 1, point.y - 1, point.x + 1, point.y + 1))
            grounded = (sample - ground).is_empty()
            if grounded == bool(matches):
                raise ValueError(f"{tag}: signal/ground assignment conflicts with full-mask metal")
            electrode["name"] = matches[0] if matches else "ground"
            if matches and matches[0] in assigned:
                raise ValueError(f"Duplicate terminal {matches[0]}")
            assigned.update(matches)
            listing["conductors"][tag]["terminal"] = electrode["name"]
    if assigned != set().union(*(set(probes) for probes in TERMINALS.values())):
        raise ValueError("Missing signal probes")
    model["coupler"] = "Q00_corner"
    model["scope"] = (
        "Local base-metal electrostatics. Readout, XY and adjacent coupler traces terminate at the crop boundary. Junctions, junction patches, bumps and bridges are omitted."
    )
    listing["probe_positions_relative_to_Q00_um"] = TERMINALS
    dump(output / "models/Q00-terminal-map.json", listing)
    dump(output / "models/Q00-geometry.json", model)
    return output / "models/Q00-geometry.json"


def _solve(run, args):
    if args.wsl_distro:
        wsl = ["wsl", "-d", args.wsl_distro]
        folder = run.resolve().as_posix()
        command = [*wsl, "--cd", folder, "--", args.palace, "-np", str(args.ranks), "palace.json"]
    else:
        command = [args.palace, "-np", str(args.ranks), "palace.json"]
    with (run / "palace.log").open("wb") as stream:
        subprocess.run(command, cwd=run, stdout=stream, stderr=subprocess.STDOUT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("stage", "pdk-root", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--palace", default=os.environ.get("PALACE_BIN", "palace"))
    parser.add_argument("--wsl-distro")
    parser.add_argument("--ranks", type=int, default=2)
    parser.add_argument("--sizes", nargs=2, type=float, default=[32, 16])
    parser.add_argument("--order", type=int, default=1)
    args = parser.parse_args()
    if args.sizes[0] <= args.sizes[1] or args.out.resolve().is_relative_to(args.stage.resolve()):
        raise ValueError(
            "Use decreasing mesh sizes and a dedicated output outside the source stage"
        )
    sys.path.insert(0, str(args.pdk_root))
    from scpdk.em import prepare, read_result
    from scpdk.io import digest, dump, load

    geometry = _extract(args.stage, args.pdk_root, args.out)
    results = []
    for label, size in zip(("coarse", "fine"), args.sizes, strict=True):
        run = args.out / "work" / label
        if not run.exists():
            prepare(geometry, run, size, args.order)
        if (
            digest(geometry) != digest(run / "geometry.json")
            or load(run / "mesh.json")["bulk_size_um"] != size
            or load(run / "palace.json")["Solver"]["Order"] != args.order
        ):
            raise ValueError("Cached run inputs differ; select a fresh output directory")
        if not (run / "postpro/terminal-C.csv").is_file():
            _solve(run, args)
        result = read_result(run)
        result["mesh"] = load(run / "mesh.json")
        result["scope"] = load(geometry)["scope"]
        result["linear_solver"] = load(run / "palace.json")["Solver"]["Linear"]
        log = (run / "palace.log").read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r"^It \d+/\d+: Index = \d+.*$", log, flags=re.M)[1:]
        result["primal_iterations_per_terminal"] = [
            int(re.search(r"PCG solver converged in (\d+) iterations", chunk).group(1))
            for chunk in chunks
        ]
        result["boundary_conditions"] = (
            "Grounded cropped ground polygons and lateral domain walls. "
            "The two silicon backsides have natural zero-normal-flux boundaries."
        )
        result["raw_csv_sha256"] = digest(run / "postpro/terminal-C.csv")
        result["config_sha256"] = digest(run / "palace.json")
        dump(args.out / "results" / f"Q00-{label}.json", result)
        shutil.copyfile(
            run / "postpro/terminal-C.csv", args.out / "results" / f"Q00-{label}-terminal-C.csv"
        )
        shutil.copyfile(run / "palace.json", args.out / "models" / f"Q00-{label}-palace.json")
        results.append(result)
    coarse, fine = (np.array(r["matrix_fF"]) for r in results)
    diagonal = np.diag(fine)
    abs_diff = abs(fine - coarse)
    names = results[1]["terminals"]
    comparisons = []
    for a, b in [
        ("Q00.A", "Q00.B"),
        ("Q00.A", "Q00.R"),
        ("Q00.B", "Q00.XY"),
        ("Q00.A", "C00-01.to_Q00"),
        ("Q00.A", "C00-08.to_Q00"),
    ]:
        i, j = names.index(a), names.index(b)
        comparisons.append(
            {
                "pair": [a, b],
                "coarse_mutual_fF": -coarse[i, j],
                "fine_mutual_fF": -fine[i, j],
                "relative_change_vs_fine_percent": 100 * abs_diff[i, j] / abs(fine[i, j]),
            }
        )
    dump(
        args.out / "results/Q00-refinement.json",
        {
            "geometry_sha256": digest(geometry),
            "mesh_sizes_um": args.sizes,
            "fem_order": args.order,
            "frobenius_relative_change_percent": 100
            * np.linalg.norm(fine - coarse)
            / np.linalg.norm(fine),
            "max_diagonal_relative_change_percent": float(max(100 * np.diag(abs_diff) / diagonal)),
            "max_abs_entry_change_fF": float(abs_diff.max()),
            "comparisons": comparisons,
            "both_primal_converged": all(r["primal_converged"] for r in results),
            "refinement_scope": "Horizontal bulk mesh size changes at fixed FEM order and fixed vertical layers. Two sample sizes do not establish an extrapolated discretization error.",
        },
    )


if __name__ == "__main__":
    main()
