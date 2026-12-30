"""Read the public Flip-Chip V1 reference without depending on a source checkout."""

import csv
import hashlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from edaq.equivalent_circuit import CircuitElement, CircuitModel, spectrum
from edaq.interfaces.analysis import Quantity
from edaq.pdk.flipchip_v1 import bundled_flipchip_v1


def _rows(archive, key, column):
    text = archive.read(key).decode("utf-8-sig")
    return {row[column]: row for row in csv.DictReader(io.StringIO(text))}


VARIANTS = ("axial-direct", "axial-filter", "side-direct", "side-filter")


def _readout(pdk, variant):
    card = pdk.readout_reference(variant)
    gap = pdk.reference_parameters["chip_gap"]
    geometry = {row["q"]: row for row in card["geometry"]}
    return {
        row["q"]: {**geometry[row["q"]], **row}
        for row in card["electrical"]
        if row["gap_um"] == gap
    }


def load_reference():
    with bundled_flipchip_v1() as pdk, ZipFile(pdk.root / "reference/tunable36.zip") as archive:
        netlist = json.loads(archive.read("layout-data/netlist.json"))
        estimates = _rows(archive, "simulation/results/36-qubit-group-estimates.csv", "device")
        junctions = _rows(archive, "layout-data/junction-targets.csv", "device")
        matrices = {
            (name, order): json.loads(
                archive.read(f"simulation/results/{name}_readout50_w1-p{order}.json")
            )
            for name in {row["representative"] for row in estimates.values()}
            for order in (2, 3)
        }
        return {
            "qubits": {
                d["id"]: (d["x_um"], d["y_um"]) for d in netlist["devices"] if d["role"] == "qubit"
            },
            "edges": [d["neighbors"] for d in netlist["devices"] if d["role"] == "coupler"],
            "nets": netlist["carrier_nets"],
            "parameters": pdk.reference_parameters,
            "review": pdk.qualification()["reference36"],
            "estimates": estimates,
            "junctions": junctions,
            "matrices": matrices,
            "readouts": [_readout(pdk, v) for v in VARIANTS],
        }


def evaluate(data, name, flux):
    # Use the group estimate for the total capacitance, including junctions.
    row = data["estimates"][name]
    ej = float(data["junctions"][name]["zero_flux_total_EJ_over_h_GHz"])
    junction = Quantity(ej / 2, "GHz")
    model = CircuitModel(
        name,
        (name,),
        (
            CircuitElement("C", 1, 0, Quantity(float(row["Ceff_fF"]) * 1e-15, "F")),
            CircuitElement("J", 1, 0, junction),
            CircuitElement("J", 1, 0, junction, flux),
        ),
    )
    result, _ = spectrum(model, {})
    return result["f01"].value, result["anharmonicity"].value * 1000


def working_point(data, name, target):
    """Search only the monotone positive half-period of a symmetric SQUID."""
    left, right = 0.0, 0.5
    if (
        not math.isfinite(target)
        or not evaluate(data, name, right)[0] <= target <= evaluate(data, name, left)[0]
    ):
        return None
    for _ in range(24):
        phi = (left + right) / 2
        if evaluate(data, name, phi)[0] > target:
            left = phi
        else:
            right = phi
    return phi, evaluate(data, name, phi)[0]


def screen_reference(executable):
    with (
        bundled_flipchip_v1() as pdk,
        ZipFile(pdk.root / "reference/tunable36.zip") as archive,
        TemporaryDirectory() as work,
    ):
        counts = {}
        for die in ("qubit", "carrier"):
            path = archive.extract(f"masks/qf36_tqtc_{die}.gds", work)
            result = pdk.run_drc(path, Path(work) / f"{die}.lyrdb", die=die, executable=executable)
            counts[die] = result["categories"]
        return counts


def export_reference(parent):
    """Extract exactly the unmodified reference masks, never the circuit exploration."""
    with (
        bundled_flipchip_v1() as pdk,
        ZipFile(pdk.root / "reference/tunable36.zip") as archive,
        TemporaryDirectory(dir=parent) as tmp,
    ):
        dest = Path(tmp) / "Q36-FlipChip-V1"
        for stem in (
            "masks/qf36_tqtc_qubit",
            "masks/qf36_tqtc_carrier",
            "assembly/qf36_flip_chip_assembly",
        ):
            for suffix in (".gds", ".oas"):
                archive.extract(stem + suffix, dest)
        for name in (
            "assembly/assembly-colors.lyp",
            "layout-data/process-request.json",
            "layout-data/netlist.json",
        ):
            archive.extract(name, dest)
        subset = {
            "profile": pdk.technology.name,
            "process_fingerprint": pdk.process_fingerprint,
            "source_manifest_sha256": hashlib.sha256(
                archive.read("delivery-manifest.json")
            ).hexdigest(),
            "scope": "Unmodified reference masks and layout data only. No tuning changes applied.",
            "fabrication_released": False,
            "carrier_screening_markers": pdk.qualification()["reference36"][
                "carrier_screening_markers"
            ],
            "files_sha256": {
                item.relative_to(dest).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
                for item in sorted(dest.rglob("*"))
                if item.is_file()
            },
        }
        (dest / "reference-subset.json").write_text(
            json.dumps(subset, indent=2) + "\n", encoding="utf-8"
        )
        target = Path(parent) / dest.name
        if target.exists():
            raise FileExistsError(str(target))
        return dest.rename(target)
