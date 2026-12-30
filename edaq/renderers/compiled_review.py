"""Static engineering review of compiled geometry in assembly coordinates."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from edaq.renderers.qf36_review import COLORS, draw
from edaq.verification import component_regions, resolved_masks


def render_compiled(design, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    regions = component_regions(design)
    masks = resolved_masks(design, regions)
    fig, axes = plt.subplots(1, 2, figsize=(17, 8), layout="constrained")
    for ax, chip in zip(axes, ("quantum", "carrier"), strict=True):
        width, height = design.chips[chip]["size"]
        ax.set_aspect("equal")
        ax.set_xlim(-width * 500, width * 500)
        ax.set_ylim(-height * 500, height * 500)
        ax.set_xlabel("Assembly x (mm)")
        ax.set_ylabel("Assembly y (mm)")
        draw(ax, masks[chip]["metal"], "#e9e9e9")
        for item in design.components.values():
            if item.chip != chip:
                continue
            role = (
                item.role
                if chip == "carrier"
                else "qubit" if item.name.startswith("Q") else "coupler"
            )
            draw(ax, regions.get((item.name, "base_metal", False)), COLORS[role])
            if chip == "quantum" and role == "qubit":
                ax.text(
                    item.pos_x * 1e3, item.pos_y * 1e3 + 0.35, item.name, ha="center", fontsize=6
                )
        ax.set_title(f"{design.name}: {chip} / {design.pdk.technology.name}")
    if "ground_bumps_um" in design.metadata:
        xs, ys = zip(*design.metadata["ground_bumps_um"], strict=True)
        for ax in axes:
            ax.scatter([x / 1e3 for x in xs], [y / 1e3 for y in ys], s=3, c="#222222")
    path = output / "assembly.png"
    fig.savefig(path, dpi=180)
    plt.close(fig)
    return path
