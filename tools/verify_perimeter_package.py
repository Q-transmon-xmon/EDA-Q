"""Generate and physically verify a four-sided Metal or QFoundry package."""

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--family", choices=("metal", "qfoundry"), default="metal")
    parser.add_argument("--rows", type=int, default=6)
    parser.add_argument("--columns", type=int, default=6)
    parser.add_argument(
        "--output", type=Path, default=state_dir(ROOT) / "artifacts/perimeter_package"
    )
    args = parser.parse_args()
    logging.disable(logging.INFO)
    output = args.output / f"{args.family}_{args.rows}x{args.columns}"
    output.mkdir(parents=True, exist_ok=True)
    print(f"Building {args.family} {args.rows}x{args.columns}", flush=True)
    if args.family == "metal":
        from edaq.layout.metal_q36 import build_metal_q36
        from edaq.topology import generate_topology

        graph = generate_topology("grid", rows=args.rows, columns=args.columns)
        assembly = build_metal_q36(graph, package_layout="four_sides")
        print("Native geometry built; verifying and exporting", flush=True)
        report = assembly.write(output, progress=lambda msg: print(msg, flush=True))
        assembly.preview(output / "preview.png")
        counts = report["package_side_counts"]
    else:
        from edaq.export import export_compiled
        from edaq.layout import RoutingPolicy, build_layout
        from edaq.pdk.providers import QFoundryProvider
        from edaq.renderers.compiled_review import render_compiled
        from edaq.topology import rectangular_topology

        topology, placement = rectangular_topology(args.rows, args.columns)
        design = build_layout(
            topology,
            placement,
            pdk=QFoundryProvider(),
            routing=RoutingPolicy(package_layout="four_sides"),
        )
        print("Native geometry passed; exporting and checking masks", flush=True)
        export_compiled(design, output)
        render_compiled(design, output)
        report = json.loads((output / "verification.json").read_text(encoding="utf-8"))
        counts = design.metadata["package_fanout"]["side_counts"]
    assert report["geometry_passed"], report
    assert max(counts.values()) - min(counts.values()) <= 1
    print(
        json.dumps({"side_counts": counts, "geometry_passed": True, "output": str(output)}),
        flush=True,
    )


if __name__ == "__main__":
    main()
