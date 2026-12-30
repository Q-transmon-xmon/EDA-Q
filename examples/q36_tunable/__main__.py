"""Build and check the full tunable Q36 flip-chip example."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import klayout.db as kdb
import klayout.rdb as krdb

from edaq.pdk.drc import run_qfoundry_drc
from edaq.pdk.qfoundry import pdk_root

from .assembly import export_assembly, geometry, labels, layer_map, read_layout
from .export import export, write_json, write_table
from .layout import build
from .model import Parameters
from .monitor import create as create_monitor
from .packaging import complete
from .readback import check
from .verification import verify


def mapped_drc(source, output, executable, *, comprehensive=False):
    layout = read_layout(source)
    top = layout.top_cell()
    # The delivered process labels and the legacy deck use different layer numbers.
    mapping = {(100, 0): (99, 0), (100, 6): (98, 0), (22, 3): (146, 1), (22, 2): (147, 1)}
    if comprehensive:
        mapping[(100, 0)] = (100, 4)
        del mapping[(100, 6)]
    applied = {}
    for original, target in mapping.items():
        layer = layout.find_layer(*original)
        if layer is None:
            continue
        if layout.find_layer(*target) is not None:
            raise ValueError(f"Conflicting DRC layer {target}")
        layout.set_info(layer, kdb.LayerInfo(*target))
        applied[str(original)] = target
    outline = geometry(top, layout.find_layer(*mapping[100, 0])).bbox()
    size = tuple(n * layout.dbu * 1e-6 for n in (outline.width(), outline.height()))
    with TemporaryDirectory(dir=output) as temp:
        view = Path(temp) / "deck-input.oas"
        layout.write(str(view))
        if comprehensive:
            deck = pdk_root() / "qfoundry/tech/drc/drc.lydrc"
            body = ElementTree.parse(deck).findtext("text")
            macro = Path(temp) / "review.drc"
            macro.write_text('source("deck-input.oas")\n' + body, encoding="utf-8")
            run = subprocess.run(
                [executable, "-b", "-r", str(macro.resolve())],
                cwd=temp,
                capture_output=True,
                timeout=300,
                check=True,
            )
            database_file = Path(temp) / "comprehensive_drc.lyrdb"
            database = krdb.ReportDatabase("QFoundry comprehensive DRC")
            database.load(str(database_file))
            count = database.num_items()
            target = output / (source.stem + "-comprehensive.lyrdb")
            shutil.copyfile(database_file, target)
            messages = (run.stdout + run.stderr).decode(errors="replace").splitlines()
            report = {
                "passed": count == 0,
                "violations": count,
                "report": target.name,
                "deck": deck.name,
                "deck_sha256": hashlib.sha256(deck.read_bytes()).hexdigest(),
                "skipped": [line for line in messages if " - skipping " in line],
            }
        else:
            report = run_qfoundry_drc(
                view,
                output / (source.stem + ".lyrdb"),
                pdk_path=pdk_root(),
                executable=executable,
                cell=top.name,
                size_m=size,
            )
    return {
        **report,
        "review_layer_mapping": applied,
        "input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    }


def compare_masks(masks, reference):
    """Report polygon XOR per layer and verify that unchanged layers and labels match."""
    differences = {}
    for die in ("qubit", "carrier"):
        path = masks / f"qf36_tqtc_{die}.gds"
        actual, previous = read_layout(path), read_layout(reference / "masks" / path.name)
        left, right = layer_map(actual), layer_map(previous)
        if actual.dbu != previous.dbu or left.keys() != right.keys():
            raise ValueError(f"Reference layer map or database unit differs for {die}")
        for pair, index in left.items():
            a, b = actual.top_cell(), previous.top_cell()
            if labels(a, index, kdb.Trans()) != labels(b, right[pair], kdb.Trans()):
                raise ValueError(f"Reference labels differ on {die} {pair}")
            delta = geometry(a, index) ^ geometry(b, right[pair])
            if not delta.is_empty():
                differences[f"{die} {pair}"] = delta.area() * actual.dbu**2
                # Retuning resonators can move ground bumps, return bridges and carrier slots.
                movable = (
                    {(148, 1), (149, 1)}
                    if die == "qubit"
                    else {(1, 0), (20, 2), (21, 2), (22, 2), (22, 3)}
                )
                if pair not in movable:
                    raise ValueError(f"Unexpected reference difference on {die} {pair}")
    return {"reference": reference.name, "xor_area_um2": differences}


def generate(output, executable, reference):
    parameters = Parameters(**json.loads(Path(__file__).with_name("parameters.json").read_text()))
    study = build(parameters)
    masks, records = output / "masks", output / "layout-data"
    records.mkdir()
    process = json.loads(Path(__file__).with_name("junction_process.json").read_text())
    write_json(records / "junction-process.json", process)
    junctions = []
    for device in study.devices:
        for index, junction in enumerate(device.junctions):
            area = junction.overlap.area() * 1e-6  # square nm to square um
            junctions.append(
                {
                    "junction": f"{device.name}.J{index}",
                    "overlap_um2": area,
                    "target_RN_ohm": process["RA_ohm_um2"] / area,
                    "nominal_CJ_fF": process["specific_capacitance_fF_per_um2"] * area,
                }
            )
    write_table(records / "junction-targets.csv", junctions)
    with TemporaryDirectory(dir=output) as temp:
        bare = Path(temp)
        export(study, bare)
        package = complete(bare, masks, parameters)
        for name in ("parameters.json", "netlist.json", "ports.csv", "devices.csv"):
            shutil.copyfile(bare / name, records / name)
    for name in ("ground-bridges.csv", "ground-bond-sites.csv", "bumps.csv"):
        (masks / name).rename(records / name)
    with (records / "bumps.csv").open() as stream:
        study.bumps = [
            (float(row["assembly_x_um"]), float(row["assembly_y_um"]))
            for row in csv.DictReader(stream)
        ]
    summary = verify(study, masks)
    for markers in masks.glob("*_drc_markers.gds"):
        markers.rename(output / markers.name)
    summary["package"] = package
    summary["assembly"] = export_assembly(masks, output / "assembly")
    paths = check(masks, records / "netlist.json")
    write_table(output / "pad-connectivity.csv", paths)
    ok_paths = len(paths) == 138 and all(r["passed"] and not r["bridge_only_path"] for r in paths)
    monitor = output / "test-chip"
    summary["monitor_probe_pads"] = create_monitor(monitor)
    dies = [*sorted(masks.glob("*.gds")), monitor / "process_monitor.gds"]
    summary["pdk_drc"] = {
        p.stem + suffix: mapped_drc(p, output, executable, comprehensive=bool(suffix))
        for p in dies
        for suffix in ("", "-comprehensive")
    }
    if reference:
        summary["reference_comparison"] = compare_masks(masks, reference)
    summary["pad_to_tip_passed"] = ok_paths
    summary["passed_local_checks"] = (
        summary["geometry_passed"]
        and ok_paths
        and all(r["passed"] for r in summary["pdk_drc"].values())
    )
    write_json(output / "verification.json", summary)
    return summary["passed_local_checks"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--reference", type=Path, help="Optional 20261130_rechecked delivery directory"
    )
    parser.add_argument("--klayout", default=os.getenv("EDAQ_KLAYOUT_EXECUTABLE", "klayout"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    passed = generate(args.output, args.klayout, args.reference)
    print(args.output / "verification.json", flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
