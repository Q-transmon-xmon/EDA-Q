"""Audit one generated review package and write its ZIP and a portable library record."""

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from edaq.pdk.flipchip_v1 import FlipChipV1Provider
from tools.build_flipchip_v1_q64 import PROFILES, design_intent


def archive(profile, package, stage, pdk):
    def read(path):
        return json.loads(path.read_bytes())

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    checked = pdk.audit_package(package)
    if read(package / "layout-data/design.json") != design_intent(profile)[0]:
        raise ValueError("Unexpected design/profile pairing")
    binding = read(package / "layout-data/process-binding.json")
    if binding["library_provenance_record_sha256"] != sha(stage / "library-provenance.json"):
        raise ValueError("Staging library provenance does not match package binding")
    if binding["process_fingerprint"] != pdk.process_fingerprint:
        raise ValueError("Input process differs from the verified process")
    verification = {}
    for die, r in read(package / "layout-data/single-die-drc.json").items():
        if not r["passed"] or sha(package / "masks" / (die + ".gds")) != r["layout_sha256"]:
            raise ValueError(f"{die} does not match its clean DRC report")
        verification[die] = r["violations"]
    dest = package.with_suffix(".zip")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        zpath = Path(tmp) / "handoff.zip"
        with ZipFile(zpath, "w", compression=ZIP_DEFLATED, compresslevel=5) as z:
            for path in sorted(package.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(package).as_posix())
        with ZipFile(zpath) as z:
            sums = dict(
                (line[66:], line[:64])
                for line in z.read("SHA256SUMS.txt").decode("utf-8-sig").splitlines()
            )
            if set(z.namelist()) != set(sums) | {"SHA256SUMS.txt"}:
                raise ValueError("Incorrect archive inventory")
            for name, expected in sums.items():
                if hashlib.sha256(z.read(name)).hexdigest() != expected:
                    raise ValueError(f"Corrupt archived payload: {name}")
        zpath.replace(dest)
    # This sidecar is for design reproduction. The foundry transfer archive retains
    # the process package's portable naming and disclosure rules.
    record = dict(
        library=profile,
        design=design_intent(profile)[0]["name"],
        archive=dest.name,
        archive_sha256=sha(dest),
        process_fingerprint=pdk.process_fingerprint,
        audit=checked,
        markers=verification,
        quantum_mask_sha256=sha(package / "masks/qubit.gds"),
        library_evidence=read(stage / "library-provenance.json"),
    )
    record_path = package.parent / (profile + "-reproduction.json")
    record_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(dest, checked["files"], record["archive_sha256"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile", choices=PROFILES)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--pdk", type=Path, default=os.environ.get("EDAQ_FLIPCHIP_V1_PDK"))
    args = p.parse_args()
    archive(args.profile, args.package, args.stage, FlipChipV1Provider(args.pdk))
