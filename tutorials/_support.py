"""Shared presentation and isolated output helpers; product APIs remain in edaq."""
# ruff: noqa: E402 - configure output/cache and the headless backend before imports

import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True

from edaq._paths import state_dir, tutorial_dir

os.environ.setdefault("MPLCONFIGDIR", str(state_dir(ROOT) / "matplotlib"))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from IPython.display import Image, display

logging.disable(logging.INFO)


class TutorialSession:
    def __init__(self, group):
        self.group = group
        base = tutorial_dir(ROOT)
        self.output = base / group
        self.output.mkdir(parents=True, exist_ok=True)
        self.skipped = []
        self.started = datetime.now(timezone.utc).isoformat()
        print(f"Python: {sys.executable}\nOutput: {self.output}")

    def qfoundry(self):
        from edaq.pdk.providers import QFoundryProvider

        try:
            return QFoundryProvider()
        except (ImportError, FileNotFoundError) as exc:
            self.skip("QFoundry native source", str(exc))
            return None

    def metal(self):
        from edaq.pdk.metal._dependency import require_quantum_metal

        try:
            require_quantum_metal()
        except ImportError as exc:
            self.skip("Metal", str(exc))
            return None
        from edaq.pdk.metal import MetalProvider

        return MetalProvider()

    def skip(self, capability, reason):
        self.skipped.append({"capability": capability, "reason": reason})
        print(f"SKIPPED {capability}: {reason}")

    def image(self, path):
        display(Image(filename=str(path)))

    def figure(self, fig, name):
        path = self.output / name
        fig.savefig(path, dpi=110, bbox_inches="tight")
        plt.close(fig)
        self.image(path)

    def reference(self):
        inventory = json.loads((ROOT / "tutorials/api_manifest.json").read_text(encoding="utf-8"))
        usage = json.loads((ROOT / "tutorials/api_usage.json").read_text(encoding="utf-8"))
        entries = {
            key: value for key, value in inventory["apis"].items() if value["group"] == self.group
        }
        assert all(name in usage for name in entries)
        print(
            f"API reference: {len(entries)} entries. Full signatures and usage recipes follow in the next Markdown cell."
        )

    def finish(self):
        payload = {
            "group": self.group,
            "started_utc": self.started,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
            "python": sys.executable,
            "executed_cells_passed": True,
            "optional_capabilities_skipped": self.skipped,
            "fabrication_released": False,
        }
        (self.output / "execution.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print("Completed; optional skips:", len(self.skipped))


def expected_error(exception, operation):
    try:
        operation()
    except exception as exc:
        print(f"Expected {type(exc).__name__}: {exc}")
        return str(exc)
    raise AssertionError(f"Expected {exception.__name__}, but the call succeeded")


def test_layout(*, count=2, name="tutorial", pdk=None):
    from edaq.layout import build_layout, place_topology
    from edaq.pdk.providers import ReferenceTestProvider
    from edaq.topology import generate_topology

    graph = generate_topology("grid", rows=1, columns=count)
    provider = pdk or ReferenceTestProvider()
    qubit = "test.island" if pdk is None else "qfoundry.fixed_qubit"
    design = build_layout(
        graph.select_models(qubit=qubit, coupler="floating_bridge"),
        place_topology(graph, pitch=3e-3),
        pdk=provider,
        name=name,
    )
    return graph, design


def draw_graph(graph, *, title="Topology"):
    import networkx as nx

    net = nx.Graph()
    net.add_nodes_from(graph.nodes)
    net.add_edges_from(graph.edges)
    fig, ax = plt.subplots(figsize=(5, 3.3))
    nx.draw_networkx(
        net, pos=graph.positions, ax=ax, node_color="#3b78a0", font_color="white", node_size=430
    )
    xs, ys = zip(*graph.positions.values(), strict=True)
    ax.set_xlim(min(xs) - 0.6, max(xs) + 0.6)
    ax.set_ylim(min(ys) - 0.6, max(ys) + 0.6)
    ax.set_aspect("equal")
    ax.set_title(title)
    return fig
