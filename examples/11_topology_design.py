"""Custom or algorithm-defined topology, explicit placement and native v4 layout.

python examples/11_topology_design.py --mode custom
python examples/11_topology_design.py --mode algorithm
"""

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir

from edaq.export import export_compiled  # noqa: E402
from edaq.layout import build_layout, place_topology  # noqa: E402
from edaq.pdk.providers import ReferenceTestProvider  # noqa: E402
from edaq.renderers.compiled_review import render_compiled  # noqa: E402
from edaq.topology import custom_topology, generate_topology  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--mode", choices=("custom", "algorithm"), default="custom")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    if args.mode == "custom":
        graph = custom_topology(
            positions={"A": (0, 0), "B": (1, 0), "C": (0, 1), "D": (1, 1)},
            edges=[("A", "B"), ("A", "C"), ("C", "D")],
        )
    else:
        graph = generate_topology(
            "grid", rows=2, columns=3, edges="connected", edge_count=5, seed=42
        )
    output = args.output or state_dir(ROOT) / "artifacts" / f"topology_{args.mode}"
    output.mkdir(parents=True, exist_ok=True)
    graph.save(output / "topology.json")
    topology = graph.select_models(qubit="test.island", coupler="floating_bridge")
    design = build_layout(
        topology,
        place_topology(graph, pitch=3e-3),
        pdk=ReferenceTestProvider(),
        name=f"topology_{args.mode}",
    )
    export_compiled(design, output)
    render_compiled(design, output)
    print(
        f"{args.mode}: {len(graph.nodes)} nodes, {len(graph.edges)} edges; geometry and GDS/OAS readback passed"
    )
    print(output)


if __name__ == "__main__":
    main()
