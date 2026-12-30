"""Generate native Metal SQUID Pocket6/fixed-coupling flip-chip geometry."""

import argparse
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir

from edaq.layout.metal_q36 import build_metal_q36  # noqa: E402
from edaq.topology import TopologyGraph, generate_topology  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument(
        "--topology", type=Path, help="Saved user/algorithm topology with cardinal grid positions"
    )
    parser.add_argument("--rows", type=int, default=2)
    parser.add_argument("--columns", type=int, default=2)
    parser.add_argument("--pitch-mm", type=float, default=4)
    parser.add_argument("--output", type=Path, default=state_dir(ROOT) / "artifacts/metal_package")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    graph = (
        TopologyGraph.load(args.topology)
        if args.topology
        else generate_topology("grid", rows=args.rows, columns=args.columns)
    )
    started = time.perf_counter()
    print("Assembling native Metal devices and ordered carrier fanout", flush=True)
    assembly = build_metal_q36(graph, pitch=args.pitch_mm * 1e-3)
    print(f"Assembly complete in {time.perf_counter() - started:.1f}s", flush=True)
    report = assembly.write(args.output, progress=lambda message: print(message, flush=True))
    print("Rendering actual geometry", flush=True)
    assembly.preview(args.output / "preview.png")
    print(
        json.dumps(
            {k: v for k, v in report.items() if k not in {"provenance", "readback"}}, indent=2
        )
    )
    print(f"Completed in {time.perf_counter() - started:.1f}s", flush=True)


if __name__ == "__main__":
    main()
