"""Compare every exported Q36 physical layer with a pre-refactor snapshot."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import klayout.db as kdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402


def compare_variant(baseline, current):
    before_files = {p.name: p for p in baseline.iterdir() if p.suffix in {".gds", ".oas"}}
    after_files = {p.name: p for p in current.iterdir() if p.suffix in {".gds", ".oas"}}
    if not before_files or before_files.keys() != after_files.keys():
        raise ValueError(f"Exported file set changed for {current.name}")
    checks = []
    for name, before_path in sorted(before_files.items()):
        before, after = kdb.Layout(), kdb.Layout()
        before.read(str(before_path))
        after.read(str(after_files[name]))
        if before.dbu != after.dbu:
            raise ValueError(f"Geometry grids differ in {name}")
        layers = {(p.layer, p.datatype) for layout in (before, after) for p in layout.layer_infos()}
        for layer, datatype in sorted(layers):
            a = kdb.Region(
                before.top_cell().begin_shapes_rec(before.layer(layer, datatype))
            ).merged()
            b = kdb.Region(after.top_cell().begin_shapes_rec(after.layer(layer, datatype))).merged()
            delta = (a ^ b).merged()
            checks.append(
                {
                    "file": name,
                    "layer": [layer, datatype],
                    "passed": delta.is_empty(),
                    "xor_area_um2": delta.area() * before.dbu**2,
                }
            )
    return {
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "baseline": str(baseline.resolve()),
        "current": str(current.resolve()),
        "baseline_sha256": {
            n: hashlib.sha256(p.read_bytes()).hexdigest() for n, p in before_files.items()
        },
        "current_sha256": {
            n: hashlib.sha256(p.read_bytes()).hexdigest() for n, p in after_files.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help=(
            "Path to an explicitly saved pre-refactor export. Temporary .cache baselines "
            "are intentionally not created or inferred."
        ),
    )
    parser.add_argument("--current", type=Path, default=state_dir(ROOT) / "artifacts")
    parser.add_argument(
        "--output",
        type=Path,
        default=state_dir(ROOT) / "artifacts/architecture_regression/geometry_comparison.json",
    )
    args = parser.parse_args()
    if not args.baseline.is_dir():
        parser.error(
            f"Baseline directory does not exist: {args.baseline}. "
            "Provide a preserved, independently identified historical export."
        )
    comparisons = {
        name: compare_variant(args.baseline / name, args.current / name)
        for name in ("qf36_fixed", "qf36_tunable")
    }
    report = {
        "scope": "All GDS/OAS polygon layers versus saved pre-module-refactor exports",
        "passed": all(c["passed"] for c in comparisons.values()),
        "variants": comparisons,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "passed": report["passed"],
                "layers_checked": {
                    name: len(result["checks"]) for name, result in comparisons.items()
                },
            },
            indent=2,
        )
    )
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
