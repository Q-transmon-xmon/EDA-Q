"""Import reviewed Q36 rules and readout evidence from the four upstream deliveries."""

import argparse
import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from edaq.pdk.flipchip_v1 import _BUNDLE_SHA  # noqa: E402

VARIANTS = ("axial-direct", "axial-filter", "side-direct", "side-filter")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def numeric_rows(data):
    rows = csv_rows(data)
    for row in rows:
        for key, value in row.items():
            try:
                row[key] = float(value)
            except ValueError:
                pass
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="scpd project containing sc-chip-pdk and designs")
    args = parser.parse_args()
    base = args.source / "sc-chip-pdk"
    deliveries = args.source / "designs/qf36/delivery/readout-four"
    upstream = base / "sc-chip-pdk-0.1.zip"
    checksum = digest(upstream.read_bytes())
    if checksum != _BUNDLE_SHA:
        raise ValueError(f"Review the new process bundle and pin _BUNDLE_SHA first: {checksum}")
    with ZipFile(upstream) as archive:
        ref_hash = digest(archive.read("sc-chip-pdk/reference/tunable36.zip"))
        process_hash = digest(archive.read("sc-chip-pdk/technology/process.json"))
    card = dict(reference_sha256=ref_hash, process_card_sha256=process_hash, variants={})
    card["q36_design_rules"] = {
        "ordinary_slot_edge_gap_min_um": 50,
        "local_coupling_window_scope": "named net pair inside the specified window only",
        "interline_ubm_to_bridge_min_um": 30,
        "bond_footprints_per_pad": 2,
        "bond_footprint_side_um": 50,
        "bond_footprint_inner_gap_um": 50,
        "coupler_projected_overlap_max_um2": 0,
        "carrier_mask_to_assembly": "(-x, y)",
        "resonator": "open-open half wave",
        "feed_port_impedance_ohm": 50,
        "coupling_trace_width_um": 8,
        "coupling_trace_pitch_um": 16,
        "readout_target_MHz": [6100, 6220, 6340, 6460, 6580, 6700],
        "direct_target_kappa_over_2pi_MHz": 1,
        "direct_chi_condition": "abs(2*chi) approximately kappa",
        "filter_target_g_over_2pi_MHz": 180,
        "filter_target_kappa_over_2pi_MHz": 5,
        "filter_reference_Purcell_us": 200,
    }
    sources = args.source / "designs/qf36/optimization/readout_variants"
    card["rule_sources_sha256"] = {
        name: digest((sources / name).read_bytes())
        for name in (
            "build.py",
            "clearance.py",
            "interline.py",
            "wiring.py",
            "resonators.py",
            "specification.py",
            "review/content.py",
            "closeout.py",
        )
    }
    reports = {}
    for name in VARIANTS:
        path = deliveries / (name + ".zip")
        with ZipFile(path) as archive:
            sums = dict(
                line.split("  ", 1)[::-1]
                for line in archive.read("SHA256SUMS.txt").decode("utf-8-sig").splitlines()
            )
            if set(archive.namelist()) != set(sums) | {"SHA256SUMS.txt"}:
                raise ValueError(f"{name}: incomplete inventory")
            for file, expected in sums.items():
                if digest(archive.read(file)) != expected:
                    raise ValueError(f"{name}: digest mismatch for {file}")
            meta = json.loads(archive.read("delivery-manifest.json"))
            if meta["variant"] != name or meta["fabrication_released"] is not False:
                raise ValueError(f"Unexpected review manifest in {name}")
            read = archive.read
            request = json.loads(read("layout-data/process-request.json"))
            if card.setdefault("process_request", request) != request:
                raise ValueError(f"{name}: different process request")
            geometry = numeric_rows(read("layout-data/readout-geometry.csv"))
            electrical = numeric_rows(read("simulation/results/readout.csv"))
            orientation, mode = name.split("-")
            qubits = {f"Q{i:02d}" for i in range(36)}
            if {r["q"] for r in geometry} != qubits or len(geometry) != 36:
                raise ValueError(f"{name}: missing or duplicate resonator")
            if any(r["orientation"] != orientation for r in geometry):
                raise ValueError(f"{name}: wrong resonator orientation")
            expected = {(q, 10) for q in qubits} | {("Q14", 9), ("Q14", 11)}
            if (
                len(electrical) != len(expected)
                or {(r["q"], r["gap_um"]) for r in electrical} != expected
            ):
                raise ValueError(f"{name}: incomplete readout corners")
            layout = json.loads(read("layout-data/layout-summary.json"))
            clearance = json.loads(read("layout-data/coupler-clearance.json"))
            rules = card["q36_design_rules"]
            bumps = numeric_rows(read("layout-data/interline-bumps.csv"))
            bump_rules = request["bump"]
            if (
                len(bumps) != layout["interline_placed_pairs"]
                or any(
                    r["section_gap_um"]
                    <= bump_rules["interline_slot_edge_gap_strictly_greater_than_um"]
                    for r in bumps
                )
                or layout["nearest_bump_um"] < bump_rules["min_center_spacing_um"]
            ):
                raise ValueError(f"{name}: inconsistent interline ground bumps")
            if (
                clearance["overlap_pairs"]
                or clearance["pair_checks"] != (4320 if mode == "filter" else 2160)
                or layout["ordinary_spacing_min_um"] < rules["ordinary_slot_edge_gap_min_um"]
            ):
                raise ValueError(f"{name}: Q36 routing or projection check failed")
            if any((r["filter_length_um"] > 0) != (mode == "filter") for r in geometry):
                raise ValueError(f"{name}: inconsistent readout/filter geometry")
            footprints = numeric_rows(read("layout-data/bond-footprints.csv"))
            if any(
                r["footprint_width_um"] != rules["bond_footprint_side_um"]
                or r["inner_gap_um"] != rules["bond_footprint_inner_gap_um"]
                for r in footprints
            ):
                raise ValueError(f"{name}: unexpected bonding footprint")
            lengths = numeric_rows(read("layout-data/control-100um-length.csv"))
            report_hashes = {}
            for ext in ("pptx", "pdf"):
                file = "加工评审说明." + ext
                reports[f"{name}/{file}"] = read(file)
                report_hashes[file] = sums[file]
            card["variants"][name] = dict(
                orientation=orientation,
                readout_mode=mode,
                geometry=geometry,
                electrical=electrical,
                layout=layout,
                coupler_clearance=clearance,
                coupler_readout=json.loads(read("simulation/results/coupler-readout.json")),
                flux=json.loads(read("simulation/results/flux-summary.json")),
                feed_flux=json.loads(read("simulation/results/feed-flux.json")),
                ordinary_control_feed_length_fraction_at_least_100um=(
                    sum(r["ground_width_100_or_greater_um"] for r in lengths)
                    / sum(r["ordinary_trace_um"] for r in lengths)
                ),
                review_pages=meta["review_pages"],
                fabrication_released=False,
                archive_sha256=digest(path.read_bytes()),
                reports_sha256=report_hashes,
            )
    plugin = ROOT / "plugins/flipchip_v1"
    for name, data in reports.items():
        dest = plugin / "readout-four" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    (ROOT / "edaq/pdk" / upstream.name).write_bytes(upstream.read_bytes())
    (plugin / "handbook.md").write_bytes((base / "handbook/README.md").read_bytes())
    (ROOT / "edaq/pdk/flipchip_v1_readout.json").write_text(
        json.dumps(card, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
