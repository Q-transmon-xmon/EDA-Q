"""Verify native Metal grid interfaces. Full package/control fanout is pending."""

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir

from edaq.layout.metal_prototype import PROFILES, build_metal_grid_prototype  # noqa: E402
from edaq.topology import generate_topology  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--rows", type=int, default=2)
    parser.add_argument("--columns", type=int, default=2)
    parser.add_argument("--pitch-mm", type=float, default=2)
    parser.add_argument("--profile", choices=("mixed", *PROFILES), default="mixed")
    parser.add_argument("--output", type=Path, default=state_dir(ROOT) / "artifacts/metal_grid")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    graph = generate_topology("grid", rows=args.rows, columns=args.columns)
    prototype = build_metal_grid_prototype(
        graph,
        pitch=args.pitch_mm * 1e-3,
        profiles=PROFILES if args.profile == "mixed" else (args.profile,),
    )
    report = prototype.write(args.output)
    prototype.preview(args.output / "preview.png")
    print(
        json.dumps(
            {
                k: v
                for k, v in report.items()
                if k not in {"provenance", "qubit_profiles", "readback"}
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
