"""Build the five Flip-Chip V1 all-tunable review layouts from EDA-Q and the source PDK.

Run as python -m tools.build_flipchip_v1_q64 PROFILE --output NEW_DIRECTORY.
The staging CLI is also useful to re-run upstream review generation and mask audits.
"""

import argparse
import csv
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from edaq.layout.presets import rectangular_topology
from edaq.pdk.flipchip_v1 import FlipChipV1Provider

PROFILES = ("qfoundry", "metal", "sqdmetal", "kqcircuits", "qpdk")


def make_cells(profile, pdk, directory):
    if profile == "qfoundry":
        from tools._flipchip_v1_qfoundry import write_qfoundry_cells

        return write_qfoundry_cells(pdk.root, directory)
    if profile in ("metal", "sqdmetal"):
        from tools._flipchip_v1_metal import write_metal_cells

        return write_metal_cells(profile, pdk.root, directory)
    from tools._flipchip_v1_kqc_qpdk import write_library_cells

    return write_library_cells(profile, pdk.root, directory)


def design_intent(profile):
    topology, positions_m = rectangular_topology(8, 8, pitch=3e-3)
    nodes = [
        {"id": q.name, "site": [i % 8, i // 8], "kind": "tunable"}
        for i, q in enumerate(topology.devices)
    ]
    return dict(
        name=f"LN64_{PROFILES.index(profile) + 1:02d}",
        assembly="flip_chip",
        backend="import",
        pitch_um=3000,
        nodes=nodes,
        edges=[dict(a=e.left, b=e.right, kind="tunable") for e in topology.couplings],
        readout_groups=[[q["id"] for q in nodes if q["site"][1] == i] for i in range(8)],
    ), {name: tuple(round(v * 1e6) for v in point) for name, point in positions_m.items()}


def generate(work, profile, pdk):
    from scpdk.io import dump
    from scpdk.layout import check_signals, contacts, draw, quantum, table
    from scpdk.layout.geometry import box

    from tools._flipchip_v1_carrier import carrier
    from tools._flipchip_v1_readback import verify_bumps, verify_qubits

    work.mkdir(parents=True, exist_ok=False)
    masks = work / "masks"
    masks.mkdir()
    ld = work / "layout-data"
    ld.mkdir()
    cells = work / "cells"
    cells.mkdir()
    spec, positions = design_intent(profile)
    evidence = make_cells(profile, pdk, cells)
    dump(work / "library-provenance.json", evidence)
    dump(ld / "design.json", spec)
    # The upstream function takes its template root from its module namespace.
    # This CLI owns one process per chip. Only the two cell files are redirected.
    with patch.object(quantum, "ROOT", work):
        qetch, qenv, fine, devices = quantum.assemble_quantum(spec, positions)
    nets, ports, cetch, cenv, protected, (qx, qy, cx, cy) = carrier(devices, positions)
    qdie, cdie = box(-qx, -qy, qx, qy), box(-cx, -cy, cx, cy)
    print("routing and geometry checked; building ground contacts", flush=True)
    ubm, bump, spans, feet, bridges, bumps = contacts(
        (qdie - qenv).merged(), (cdie - cenv).merged(), nets, protected
    )
    labels = []
    sites = []
    for nx, ny in ((-1, 0), (1, 0), (0, 1), (0, -1)):
        edge = sorted(
            (p for p in ports if (p["normal_x"], p["normal_y"]) == (nx, ny)),
            key=lambda p: p["assembly_y_um"] if nx else p["assembly_x_um"],
        )
        for p in edge:
            x, y = p["assembly_x_um"], p["assembly_y_um"]
            labels.extend(
                [
                    (p["id"], x - ny * 100, y + nx * 100, (68, 4)),
                    (p["id"], x - nx * 410 - ny * 44, y - ny * 410 + nx * 44, (68, 3)),
                ]
            )
        for a, b in zip(edge, edge[1:], strict=False):
            x = (a["assembly_x_um"] + b["assembly_x_um"]) / 2
            y = (a["assembly_y_um"] + b["assembly_y_um"]) / 2
            w, h = (120, 80) if nx else (80, 120)
            landing = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            if not (landing & cenv).is_empty() or not (landing - cdie).is_empty():
                raise ValueError(f"Ground bond landing touches signal at {x},{y}")
            sites.append(
                dict(
                    id=f"GND{len(sites):03d}",
                    assembly_x_um=x,
                    assembly_y_um=y,
                    width_um=w,
                    height_um=h,
                )
            )
    draw(
        masks / "qubit",
        "qubit",
        {
            (1, 0): qetch,
            (2, 0): fine[2],
            (4, 0): fine[4],
            (100, 0): qdie,
            (148, 1): ubm,
            (149, 1): bump,
        },
        [(d["id"], d["x_um"], d["y_um"] + 150, (68, 2)) for d in devices],
        False,
    )
    draw(
        masks / "carrier",
        "carrier",
        {(1, 0): cetch, (22, 2): spans, (22, 3): feet, (100, 0): cdie, (20, 2): ubm, (21, 2): bump},
        labels,
        True,
    )
    netlist = dict(
        devices=devices,
        edges=spec["edges"],
        carrier_nets=nets,
        readout_groups=spec["readout_groups"],
    )
    dump(ld / "netlist.json", netlist)
    for name, rows in [
        ("ports", ports),
        ("ground-bond-sites", sites),
        ("bumps", bumps),
        ("ground-bridges", bridges),
    ]:
        table(ld / (name + ".csv"), rows)
    print("validating exported electrical networks", flush=True)
    verified = check_signals(masks / "carrier.gds", nets, cdie)
    checks = dict(
        isolated_signal_networks=verified,
        bump_pairs=len(bumps),
        ground_bridges=len(bridges),
        independent_qubit_readback=verify_qubits(masks / "qubit.gds", cells, devices),
        registered_bumps=verify_bumps(masks / "qubit.gds", masks / "carrier.gds", pdk.process),
    )
    dump(ld / "geometry-check.json", checks)
    drc = {}
    for die in ("qubit", "carrier"):
        r = pdk.run_drc(masks / (die + ".gds"), work / (die + ".lyrdb"), die=die)
        r.pop("report")
        drc[die] = r
    dump(ld / "single-die-drc.json", drc)
    print("screening", [(d, r["violations"]) for d, r in drc.items()], flush=True)


def package(work, destination, profile, pdk, em_evidence=None):
    from scpdk.io import digest, dump, load, publish
    from scpdk.package import build_review

    from tools._flipchip_v1_handoff import prepare_data

    ld = work / "layout-data"
    spec = load(ld / "design.json")
    if spec != design_intent(profile)[0]:
        raise ValueError("Staged design intent does not match the requested library and topology")
    screening = load(ld / "single-die-drc.json")
    for die in ("qubit", "carrier"):
        result = screening[die]
        if (
            result["layout_sha256"] != digest(work / "masks" / (die + ".gds"))
            or result["process_fingerprint"] != pdk.process_fingerprint
        ):
            raise ValueError(f"{die}: staging mask or process differs from the DRC input")
        if not result["passed"]:
            raise ValueError(f"{die}: engineering DRC has {result['violations']} violations")
    if em_evidence is not None:
        for section in ("models", "results"):
            src = em_evidence / section
            if not src.is_dir():
                raise ValueError(f"Missing simulation evidence section: {src}")
            shutil.copytree(src, work / "simulation" / section, dirs_exist_ok=True)
    dump(
        ld / "process-binding.json",
        {
            "profile": pdk.process["profile_id"],
            "process_fingerprint": pdk.process_fingerprint,
            "source_template_sha256": {
                name: digest(work / "cells" / (name + ".oas")) for name in ("transmon", "coupler")
            },
            "library_provenance_record_sha256": digest(work / "library-provenance.json"),
            "platform_confirmed": pdk.process["platform_confirmed"],
            "package_limits_pending_confirmation": {
                "qubit_die_mm": [23.76, 23.76],
                "carrier_die_mm": [47.3, 47.3],
                "signal_bonds": 256,
                "ground_bond_landing_sites": 252,
                "pad_pitch_um": 600,
            },
            "readout_plan": "Eight resonators per row; first six centerlines from reference and last two extrapolated in span. Loaded frequency allocation and linewidth require RF verification.",
        },
    )

    def rows(name):
        with (ld / (name + ".csv")).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    prepare_data(
        work,
        pdk.root,
        load(ld / "netlist.json"),
        rows("ports"),
        rows("bumps"),
        rows("ground-bridges"),
        profile,
    )
    with publish(destination) as out:
        build_review(spec, out, work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("--pdk", type=Path, default=os.environ.get("EDAQ_FLIPCHIP_V1_PDK"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--stage", type=Path, help="Keep native source-cell evidence and intermediate files"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--masks-only", action="store_true")
    mode.add_argument("--package-only", action="store_true")
    parser.add_argument(
        "--em-evidence", type=Path, help="Directory with mask-bound simulation models/ and results/"
    )
    args = parser.parse_args()
    pdk = FlipChipV1Provider(args.pdk)
    sys.path.insert(0, str(pdk.root))
    if args.masks_only or args.package_only:
        if not args.stage:
            parser.error("--stage is required for separate steps")
    with tempfile.TemporaryDirectory() as tmp:
        work = (args.stage or Path(tmp) / "source").resolve()
        if not args.package_only:
            generate(work, args.profile, pdk)
        if not args.masks_only:
            package(work, args.output, args.profile, pdk, args.em_evidence)


if __name__ == "__main__":
    main()
