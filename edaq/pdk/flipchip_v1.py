"""EDA-Q process adapter for the sc-chip-pdk flip-chip engineering profile."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from .technology import CPWProfile, MaskLayer, ProcessRules, Technology

_NAME = "Flip-Chip V1"
_BUNDLE = Path(__file__).with_name("sc-chip-pdk-0.1.zip")
_BUNDLE_SHA = "b361a7b19cce6611c5138913dbc3cfc0e2f0b3db4b7d3990850026fef7a08ee0"
_PROCESS = "technology/process.json"
_DECK = "technology/single-die.drc"
_REFERENCE = "reference/tunable36.zip"


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mask(pair, polarity="positive"):
    layer, datatype = map(int, pair.split("/"))
    return MaskLayer(layer, datatype, polarity)


def _csv(archive, name):
    with archive.open(name) as stream:
        return list(csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")))


@contextmanager
def bundled_flipchip_v1():
    """Open the packaged Flip-Chip V1 snapshot in a private temporary directory."""
    with TemporaryDirectory(prefix="edaq-flipchip-v1-") as work:
        with _BUNDLE.open("rb") as stream:
            if hashlib.sha256(stream.read()).hexdigest() != _BUNDLE_SHA:
                raise ValueError("Flip-Chip V1 bundle checksum mismatch")
            with ZipFile(stream) as archive:
                archive.extractall(work)
        yield FlipChipV1Provider(Path(work) / "sc-chip-pdk")


class FlipChipV1Provider:
    """Load a portable sc-chip-pdk root and the checksum-verified Q36 reference archive.

    The process card retains its published units. EDA-Q Technology uses metres.
    For a delivery decision use audit_package on the actual handoff directory.
    """

    def __init__(self, path: str | Path = ""):
        supplied = path or os.environ.get("EDAQ_FLIPCHIP_V1_PDK")
        self.root = Path(supplied or Path.cwd()).resolve()
        if not (self.root / _PROCESS).is_file():
            raise FileNotFoundError("Pass the sc-chip-pdk root or set EDAQ_FLIPCHIP_V1_PDK")
        files = {
            _PROCESS,
            _DECK,
            _REFERENCE,
            "reference/tunable36.sha256",
            "reference/manifest.sha256",
            "technology/assembly.lyp",
            "handbook/README.md",
            "examples/approval-template.json",
            "verification/klayout-drc.json",
            "verification/reference36-carrier.lyrdb",
            "verification/native-builds.json",
            "verification/README.md",
            "cells/coupler.oas",
            "cells/transmon.oas",
            "cells/readout.json",
        }
        files.update(
            p.relative_to(self.root).as_posix()
            for p in (self.root / "scpdk").rglob("*")
            if p.suffix in {".py", ".cjs"}
        )
        self._hashes = {name: _sha(self.root / name) for name in sorted(files)}
        inventory = "".join(f"{digest}  {name}\n" for name, digest in self._hashes.items())
        self.process_fingerprint = hashlib.sha256(inventory.encode("utf-8")).hexdigest()
        expected = (self.root / "reference/tunable36.sha256").read_text("ascii").split()[0]
        if self._hashes[_REFERENCE] != expected:
            raise ValueError("Q36 reference archive SHA-256 mismatch")
        self._process = json.loads((self.root / _PROCESS).read_bytes())
        if self._process["profile_id"] != "flip_chip_reference_v1":
            raise ValueError("Unsupported sc-chip-pdk process profile")
        with ZipFile(self.root / _REFERENCE) as archive:
            manifest = archive.read("delivery-manifest.json")
            hashes = (self.root / "reference/manifest.sha256").read_text("ascii").splitlines()
            if hashlib.sha256(manifest).hexdigest() not in hashes:
                raise ValueError("Q36 delivery manifest SHA-256 mismatch")
            metadata = json.loads(manifest)
            self._reference = json.loads(archive.read("layout-data/parameters.json"))
            netlist = json.loads(archive.read("layout-data/netlist.json"))
            control = json.loads(archive.read("simulation/previous/models/cpw_15.5_2_si.json"))
            self._reference_review = {
                "status": metadata["status"],
                "fabrication_released": metadata["fabrication_released"],
                "devices_by_role": dict(Counter(d["role"] for d in netlist["devices"])),
                "carrier_networks": len(netlist["carrier_nets"]),
                "signal_pads": len(_csv(archive, "layout-data/ports.csv")),
                "bump_pairs": len(_csv(archive, "layout-data/bumps.csv")),
                "ground_bridges": len(_csv(archive, "layout-data/ground-bridges.csv")),
                "feed_spacing_sweep": _csv(archive, "simulation/tolerance/feed.csv"),
                "junction_requests": _csv(archive, "layout-data/junction-requests.csv"),
            }
        self._reference_review["carrier_screening_markers"] = json.loads(
            (self.root / "verification/klayout-drc.json").read_bytes()
        )["reference36"]
        self._reference_review["historical_probe_labels_at_origin"] = 48
        card, params = self._process, self._reference
        roles = {net["role"] for net in netlist["carrier_nets"]}
        profiles = {}
        for role in sorted(roles):
            radii = {net["radius_um"] for net in netlist["carrier_nets"] if net["role"] == role}
            if len(radii) != 1:
                raise ValueError(f"Ambiguous Q36 bend radius for {role}")
            readout = role in {"feedline", "resonator"}
            width = params["readout_core_width"] if readout else control["width_um"]
            profiles[role] = CPWProfile(
                width * 1e-6, card["nominal_slot_um"] * 1e-6, radii.pop() * 1e-6
            )
        mask, bridge = card["mask_layers"], card["airbridge"]
        if mask["qubit_base_clearance"] != mask["carrier_base_clearance"]:
            raise ValueError("The single-die deck expects a common base-etch layer")
        self.technology = Technology(
            name=_NAME,
            rules=ProcessRules(
                min_width=params["min_width"] * 1e-6,
                min_space=params["min_space"] * 1e-6,
                grid=card["coordinate_system"]["database_unit_um"] * 1e-6,
                capacitive_gap=params["coupling_gap"] * 1e-6,
            ),
            cpw=profiles,
            layers={
                "base_metal": _mask(mask["qubit_base_clearance"], "negative"),
                "junction": _mask(mask["junction"]),
                "patch": _mask(mask["junction_patch"]),
                "bridge": _mask(bridge["bridge_layer"]),
                "bridge_contact": _mask(bridge["contact_layer"]),
            },
            bonding_layers={
                die: {kind: _mask(mask[f"{source}_{kind}"]) for kind in ("ubm", "bump")}
                for die, source in (("quantum", "qubit"), ("carrier", "carrier"))
            },
            effective_permittivity=params["effective_permittivity"],
            status=card["status"],
        )

    @property
    def process(self):
        """Original process card including units, provenance and unresolved fields."""
        return deepcopy(self._process)

    @property
    def reference_parameters(self):
        """Actual dimensions in the hash-checked Q36 layout parameters (µm)."""
        return deepcopy(self._reference)

    def readout_reference(self, variant):
        """Return one reviewed Q36 variant, including per-device geometry and local model results."""
        source = Path(__file__).with_name("flipchip_v1_readout.json")
        raw = source.read_bytes()
        card = json.loads(raw)
        if (
            card["reference_sha256"] != self._hashes[_REFERENCE]
            or card["process_card_sha256"] != self._hashes[_PROCESS]
        ):
            raise ValueError("Q36 readout supplement requires the matching sc-chip-pdk snapshot")
        variants = card.pop("variants")
        if variant not in variants:
            raise ValueError(
                f"Unknown Q36 readout variant {variant!r}. Choose from {sorted(variants)}"
            )
        return {
            **card,
            **variants[variant],
            "variant": variant,
            "supplement_sha256": hashlib.sha256(raw).hexdigest(),
        }

    def provenance(self):
        return {
            "provider": type(self).__name__,
            "profile_id": self._process["profile_id"],
            "root": str(self.root),
            "resources_sha256": dict(self._hashes),
            "process_fingerprint": self.process_fingerprint,
        }

    def qualification(self):
        """Report process-card and reference evidence independently of new designs."""
        card = self._process
        missing = [key for key, value in card["verification"].items() if value is None]
        if not card["platform_confirmed"]:
            missing.append("platform_confirmation")
        if "pending" in card["substrate"].lower():
            missing.append("substrate")
        return {
            "status": card["status"],
            "platform_confirmed": card["platform_confirmed"],
            "fabrication_released": False,
            "missing_evidence": sorted(missing),
            "reference36": deepcopy(self._reference_review),
            "source": _PROCESS,
            "reference_archive": _REFERENCE,
            "process_fingerprint": self.process_fingerprint,
        }

    def run_drc(self, layout, report, *, die, executable=None, timeout=600):
        """Run the original KLayout single-die engineering screen on a GDS/OAS mask."""
        import klayout.db as kdb
        import klayout.rdb as krdb

        if die not in {"carrier", "qubit"}:
            raise ValueError("die must be carrier or qubit")
        layout, report = Path(layout).resolve(), Path(report).resolve()
        if report.suffix.lower() != ".lyrdb" or report == layout:
            raise ValueError("Choose a separate .lyrdb output for the marker database")
        mask = kdb.Layout()
        mask.read(str(layout))
        if len(mask.top_cells()) != 1 or mask.top_cell().is_empty():
            raise ValueError("Expected one nonempty top cell in single-die mask")
        # A missing input layer makes KLayout inclusion rules pass vacuously.
        required = [(100, 0), (1, 0)]
        if die == "carrier":
            required.extend([(20, 2), (21, 2), (22, 2), (22, 3)])
        else:
            required.extend([(148, 1), (149, 1)])
        for pair in required:
            index = mask.find_layer(*pair)
            if index is None or kdb.Region(mask.top_cell().begin_shapes_rec(index)).is_empty():
                raise ValueError(f"{die} flip-chip mask missing geometry on {pair}")
        deck = self.root / _DECK
        if _sha(deck) != self._hashes[_DECK]:
            raise ValueError("Screening deck changed since the process snapshot was loaded")
        report.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=report.parent) as temp:
            output = Path(temp) / "markers.lyrdb"
            command = [
                str(executable or os.environ.get("EDAQ_KLAYOUT_EXECUTABLE") or "klayout"),
                "-b",
                "-r",
                str(deck),
                "-rd",
                f"input={layout}",
                "-rd",
                f"output={output}",
                "-rd",
                f"die={die}",
            ]
            run = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
            if run.returncode or not output.is_file():
                message = (run.stderr or run.stdout).decode("utf-8", errors="replace")
                raise RuntimeError(
                    f"KLayout screening failed ({run.returncode}): {message[-4000:]}"
                )
            database = krdb.ReportDatabase("sc-chip-pdk")
            database.load(str(output))
            count = database.num_items()
            categories = Counter(
                (node.text or "").strip("'")
                for node in ElementTree.parse(output).findall("./items/item/category")
            )
            output.replace(report)
        return {
            "status": "violations" if count else "clean",
            "passed": count == 0,
            "scope": "single_die_engineering_screen",
            "fabrication_released": False,
            "die": die,
            "violations": count,
            "categories": dict(categories),
            "report": str(report),
            "deck_sha256": self._hashes[_DECK],
            "layout_sha256": _sha(layout),
            "process_fingerprint": self.process_fingerprint,
        }

    def audit_package(self, package, *, python=sys.executable, timeout=900):
        """Run scpdk audit, including authorization checks on released deliveries."""
        run = subprocess.run(
            [str(python), "-B", "-m", "scpdk", "audit", str(Path(package).resolve())],
            cwd=self.root,
            capture_output=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        if run.returncode:
            message = (run.stderr or run.stdout).decode("utf-8", errors="replace")
            raise ValueError(f"scpdk audit failed: {message[-4000:]}")
        return json.loads(run.stdout)
