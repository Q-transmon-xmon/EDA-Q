"""Compare freshly compiled EDA-Q QF36 fixed masks to the archived scpd v1.

The archive is an external regression oracle, never a runtime geometry input.
"""

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402
from edaq.packaging import disk  # noqa: E402
from edaq.qf36 import build_qf36_variant  # noqa: E402
from edaq.qf36_masks import read_layer  # noqa: E402
from edaq.verification import component_regions, resolved_masks  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=state_dir(ROOT) / "artifacts/qf36_fixed")
    parser.add_argument(
        "--exported-only",
        action="store_true",
        help="Compare already exported masks without rebuilding",
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    design = None if args.exported_only else build_qf36_variant("fixed")
    source = args.reference / "designs/qf36/archive/v1_fixed_coupling/output"
    regions = component_regions(design) if design is not None else None
    masks = resolved_masks(design, regions) if design is not None else None
    import klayout.db as kdb

    checks = []
    for name, chip, file, layer, mirror in (
        ("quantum_base", "quantum", "qf36_qubit_review.gds", (1, 0), False),
        ("carrier_base", "carrier", "qf36_carrier_review.gds", (1, 0), True),
        ("junction", "quantum", "qf36_qubit_review.gds", (2, 0), False),
        ("patch", "quantum", "qf36_qubit_review.gds", (4, 0), False),
        ("quantum_ubm", "quantum", "qf36_qubit_review.gds", (148, 1), False),
        ("quantum_bump", "quantum", "qf36_qubit_review.gds", (149, 1), False),
        ("carrier_ubm", "carrier", "qf36_carrier_review.gds", (20, 2), True),
        ("carrier_bump", "carrier", "qf36_carrier_review.gds", (21, 2), True),
    ):
        if args.exported_only:
            current = read_layer(args.output / f"qf36_fixed_{chip}.gds", layer, mirror)
        elif name.endswith("_base"):
            current = masks[chip]["gap"]
        elif name.endswith(("_ubm", "_bump")):
            policy = design.metadata["ground_bump_policy"]
            diameter = policy["ubm_um" if name.endswith("_ubm") else "diameter_um"]
            current = kdb.Region()
            for x, y in design.metadata["ground_bumps_um"]:
                current += disk(x, y, diameter)
        else:
            current = kdb.Region()
            for (_, semantic, subtract), region in regions.items():
                if semantic == name and not subtract:
                    current += region
        reference = read_layer(source / file, layer, mirror)
        delta = (current ^ reference).merged()
        checks.append(
            {"mask": name, "passed": delta.is_empty(), "difference_area_um2": delta.area() * 1e-6}
        )
    report = {
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "scope": "Base, Josephson junction, patch, UBM and bump masks; archived scpd v1 reference",
        "reference_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.glob("*review.gds")
        },
        "comparison_source": "exported_masks" if args.exported_only else "fresh_compilation",
        "pdk": (
            design.pdk.provenance()
            if design is not None
            else json.loads((args.output / "design.json").read_text(encoding="utf-8"))["metadata"][
                "pdk_provenance"
            ]
        ),
    }
    if args.exported_only:
        report["exported_sha256"] = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(args.output.glob("qf36_fixed_*.gds"))
        }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "reference_comparison.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
