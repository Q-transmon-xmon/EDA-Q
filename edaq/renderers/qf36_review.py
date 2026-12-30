"""Readable reviews reconstructed from exported masks, with true holes."""

from pathlib import Path
from types import SimpleNamespace

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PatchCollection
from matplotlib.patches import Patch, PathPatch
from matplotlib.path import Path as PlotPath

from edaq.pdk.qfoundry import DBU, box
from edaq.qf36_masks import component_regions, floor, read_layer

COLORS = dict(
    qubit="#2467a0",
    coupler="#a3528f",
    drive="#3c81b9",
    qubit_flux="#399b94",
    coupler_flux="#c24742",
    resonator="#be901b",
    feedline="#303030",
)


def draw(ax, region, color, scale=0.001, alpha=1):
    patches = []
    for polygon in region.each():
        points, codes = [], []
        rings = [
            list(polygon.each_point_hull()),
            *(list(polygon.each_point_hole(i)) for i in range(polygon.holes())),
        ]
        for ring in rings:
            points.extend(
                [(p.x * DBU * scale, p.y * DBU * scale) for p in ring]
                + [(ring[0].x * DBU * scale, ring[0].y * DBU * scale)]
            )
            codes.extend(
                [PlotPath.MOVETO, *([PlotPath.LINETO] * (len(ring) - 1)), PlotPath.CLOSEPOLY]
            )
        patches.append(PathPatch(PlotPath(points, codes)))
    ax.add_collection(PatchCollection(patches, facecolor=color, edgecolor="none", alpha=alpha))


def render_qf36(design, output):
    output = Path(output)
    # Rendering needs signal geometry, not a second ground-bump placement.
    devices, routes = [], []
    for component in design.components.values():
        regions = component_regions(design, component)
        metal = regions[("base_metal", False)]
        if component.chip == "quantum":
            devices.append(SimpleNamespace(component=component, metal=metal))
        else:
            routes.append(SimpleNamespace(component=component, core=metal))
    masks = SimpleNamespace(devices=devices, routes=routes)
    qgap = read_layer(output / "qf36_tqtc_qubit.gds", (1, 0))
    cgap = read_layer(output / "qf36_tqtc_carrier.gds", (1, 0), True)
    qmetal = (floor(design.metadata["qf36_parameters"]["qubit_die_um"]) - qgap).merged()
    cmetal = (floor(design.metadata["qf36_parameters"]["carrier_die_um"]) - cgap).merged()
    jj = read_layer(output / "qf36_tqtc_qubit.gds", (2, 0))
    patches = read_layer(output / "qf36_tqtc_qubit.gds", (4, 0))
    fig, axes = plt.subplots(1, 2, figsize=(17, 8), layout="constrained")
    for ax in axes:
        ax.set_aspect("equal")
        ax.set_xlim(-12, 12)
        ax.set_ylim(-10, 10)
        ax.set_xlabel("Assembly x (mm)")
        ax.set_ylabel("Assembly y (mm)")
    axes[0].set_title("Quantum die: 36 qubits + 60 tunable SQUID couplers")
    axes[1].set_title("Carrier: 174 complete signals, one metal layer")
    draw(axes[0], qmetal, "#e9e9e9")
    for record in masks.devices:
        item = record.component
        role = "qubit" if item.name.startswith("Q") else "coupler"
        draw(axes[0], record.metal & qmetal, COLORS[role])
        if role == "qubit":
            axes[0].text(
                item.pos_x * 1000, item.pos_y * 1000 + 0.35, item.name, ha="center", fontsize=7
            )
    for net in masks.routes:
        draw(axes[1], net.core & cmetal, COLORS[net.component.role])
    fig.legend(
        handles=[
            Patch(facecolor=COLORS[role], label=role.replace("_", " "))
            for role in ["drive", "qubit_flux", "coupler_flux", "resonator", "feedline"]
        ],
        loc="outside lower center",
        ncol=5,
    )
    fig.savefig(output / "qf36_assembly.png", dpi=180)
    plt.close(fig)
    fig, axes = plt.subplots(2, 1, figsize=(13, 10), layout="constrained")
    clip = box(-2200, -2600, 2200, 2100)
    for ax in axes:
        ax.set_aspect("equal")
        ax.set_xlim(-2.2, 2.2)
        ax.set_ylim(-2.6, 2.1)
        ax.set_xlabel("Assembly x (mm)")
        ax.set_ylabel("Assembly y (mm)")
    draw(axes[0], qmetal & clip, "#e9e9e9")
    for record in masks.devices:
        role = "qubit" if record.component.name.startswith("Q") else "coupler"
        draw(axes[0], record.metal & qmetal & clip, COLORS[role])
    for net in masks.routes:
        draw(axes[1], net.core & cmetal & clip, COLORS[net.component.role])
    axes[0].set_title("Interior devices: distinct A/B islands and coupling arms")
    axes[1].set_title("Interior carrier: ordered control lanes and reserved readout bands")
    fig.savefig(output / "qf36_interior.png", dpi=180)
    plt.close(fig)
    item = design.get_component("Q00")
    x, y = item.pos_x * 1e6, item.pos_y * 1e6
    fig, axes = plt.subplots(1, 2, figsize=(13, 6), layout="constrained")
    for ax, (dx, dy) in zip(axes, [(280, 260), (60, 55)], strict=False):
        clip = box(x - dx, y - dy, x + dx, y + dy)
        draw(ax, qmetal & clip, "#2467a0", scale=1)
        draw(ax, jj & clip, "#d94d38", scale=1)
        draw(ax, patches & clip, "#f1bd3c", scale=1, alpha=0.7)
        ax.set_aspect("equal")
        ax.set_xlim(x - dx, x + dx)
        ax.set_ylim(y - dy, y + dy)
        ax.set_xlabel("Assembly x (um)")
        ax.set_ylabel("Assembly y (um)")
    axes[0].set_title("Q00: original PDK draw_pad, two contact cuts per island")
    axes[1].set_title("Two original Manhattan PCells and four patches")
    fig.savefig(output / "qf36_local_q00.png", dpi=200)
    plt.close(fig)
