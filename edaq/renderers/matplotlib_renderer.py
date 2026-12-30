"""
Matplotlib renderer for visualizing designs.
"""

from typing import TYPE_CHECKING

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import PatchCollection
from matplotlib.patches import Polygon as MPLPolygon

if TYPE_CHECKING:
    from edaq.core.design import Design

from edaq.renderers.base import RendererBase
from edaq.utils.logger import get_logger

logger = get_logger(__name__)


class MatplotlibRenderer(RendererBase):
    """
    Renderer for visualizing designs using Matplotlib.

    Creates 2D plots showing component geometry with different
    colors for different layers.

    Example:
        >>> design = Design()
        >>> # ... add components
        >>> renderer = MatplotlibRenderer(design)
        >>> fig = renderer.render()
        >>> plt.show()
    """

    def __init__(
        self,
        design: "Design",
        figsize: tuple[float, float] = (12, 10),
        dpi: int = 100,
        show_ports: bool = True,
        show_refpoints: bool = False,
        **options,
    ):
        """
        Initialize Matplotlib renderer.

        Args:
            design: Design to render
            figsize: Figure size (width, height) in inches
            dpi: Resolution in dots per inch
            show_ports: Whether to show component ports
            show_refpoints: Whether to show reference points
            **options: Additional options
        """
        super().__init__(design, **options)
        self.figsize = figsize
        self.dpi = dpi
        self.show_ports = show_ports
        self.show_refpoints = show_refpoints

        # Layer colors
        self.layer_colors = {
            "base_metal": "#4A90E2",  # Blue
            "junction": "#E24A4A",  # Red
            "airbridge": "#50C878",  # Green
            "etch": "#FFA500",  # Orange
            "text": "#808080",  # Gray
        }

        # Subtract regions (ground plane cutouts)
        self.subtract_color = "#FFFFFF"  # White
        self.subtract_edgecolor = "#CCCCCC"  # Light gray

    def render(self) -> plt.Figure:
        """
        Render design to Matplotlib figure.

        Returns:
            Matplotlib Figure object
        """
        fig, ax = plt.subplots(figsize=self.figsize, dpi=self.dpi)

        # Set aspect ratio to equal
        ax.set_aspect("equal")

        # Get geometry
        polygons_df = self.design.geometry.polygons

        if len(polygons_df) == 0:
            logger.warning("No geometry to render")
            ax.text(0.5, 0.5, "No geometry", transform=ax.transAxes, ha="center", va="center")
            return fig

        # Render each layer
        layers = polygons_df["layer"].unique()

        for layer_name in layers:
            layer_geoms = polygons_df[polygons_df["layer"] == layer_name]

            # Separate normal and subtract geometries
            normal_geoms = layer_geoms[layer_geoms["subtract"].eq(False)]
            subtract_geoms = layer_geoms[layer_geoms["subtract"].eq(True)]

            # Render normal geometries
            if len(normal_geoms) > 0:
                color = self.layer_colors.get(layer_name, "#888888")
                self._render_geometries(ax, normal_geoms, color, layer_name)

            # Render subtract geometries (ground cutouts)
            if len(subtract_geoms) > 0:
                self._render_geometries(
                    ax,
                    subtract_geoms,
                    self.subtract_color,
                    f"{layer_name} (cutout)",
                    edgecolor=self.subtract_edgecolor,
                    linestyle="--",
                )

        # Show ports
        if self.show_ports:
            self._render_ports(ax)

        # Show reference points
        if self.show_refpoints:
            self._render_refpoints(ax)

        # Set labels and title
        ax.set_xlabel("X (μm)", fontsize=12)
        ax.set_ylabel("Y (μm)", fontsize=12)
        ax.set_title(f"Design: {self.design.name}", fontsize=14, fontweight="bold")

        # Add legend
        ax.legend(loc="upper right", framealpha=0.9)

        # Grid
        ax.grid(True, alpha=0.3, linestyle=":", linewidth=0.5)

        # Auto-adjust limits
        self._auto_adjust_limits(ax, polygons_df)

        plt.tight_layout()

        logger.info(f"Rendered {len(polygons_df)} geometries")
        return fig

    def _render_geometries(
        self,
        ax: plt.Axes,
        geoms_df,
        color: str,
        label: str,
        edgecolor: str = "black",
        linestyle: str = "-",
    ) -> None:
        """Render a set of geometries."""
        patches = []

        for _idx, row in geoms_df.iterrows():
            geom = row["geometry"]

            if geom.geom_type == "Polygon":
                coords = np.array(geom.exterior.coords)
                # Convert to micrometers
                coords_um = coords * 1e6
                patch = MPLPolygon(coords_um, closed=True)
                patches.append(patch)

            elif geom.geom_type == "MultiPolygon":
                for poly_geom in geom.geoms:
                    coords = np.array(poly_geom.exterior.coords)
                    coords_um = coords * 1e6
                    patch = MPLPolygon(coords_um, closed=True)
                    patches.append(patch)

        if patches:
            collection = PatchCollection(
                patches,
                facecolor=color,
                edgecolor=edgecolor,
                linewidth=0.5,
                linestyle=linestyle,
                alpha=0.7,
                label=label,
            )
            ax.add_collection(collection)

    def _render_ports(self, ax: plt.Axes) -> None:
        """Render component ports as arrows."""
        for comp_name, comp in self.design.components.items():
            for port_name in comp.ports.list():
                port = comp.ports.get(port_name)
                pos = port["position"]
                direction = port["direction"]

                # Convert position to micrometers
                x_um = pos[0] * 1e6
                y_um = pos[1] * 1e6

                # Calculate arrow direction
                angle_rad = np.radians(direction)
                dx = 30 * np.cos(angle_rad)  # Arrow length in μm
                dy = 30 * np.sin(angle_rad)

                # Draw arrow
                ax.arrow(
                    x_um,
                    y_um,
                    dx,
                    dy,
                    head_width=15,
                    head_length=10,
                    fc="red",
                    ec="red",
                    alpha=0.6,
                    linewidth=1.5,
                )

                # Add label (only for first few to avoid clutter)
                if len(comp.ports.list()) <= 4:
                    ax.text(
                        x_um + dx * 1.5,
                        y_um + dy * 1.5,
                        f"{comp_name}.{port_name}",
                        fontsize=8,
                        ha="center",
                        bbox=dict(boxstyle="round,pad=0.3", facecolor="yellow", alpha=0.5),
                    )

    def _render_refpoints(self, ax: plt.Axes) -> None:
        """Render reference points as markers."""
        for comp_name, comp in self.design.components.items():
            for ref_name, pos in comp.refpoints.items():
                x_um = pos[0] * 1e6
                y_um = pos[1] * 1e6

                ax.plot(x_um, y_um, "g+", markersize=10, markeredgewidth=2)
                ax.text(x_um + 5, y_um + 5, f"{comp_name}.{ref_name}", fontsize=7, color="green")

    def _auto_adjust_limits(self, ax: plt.Axes, polygons_df) -> None:
        """Automatically adjust plot limits based on geometry."""
        # Get bounding box of all geometry
        all_bounds: list[tuple[float, float, float, float]] = []
        for _idx, row in polygons_df.iterrows():
            geom = row["geometry"]
            bounds = geom.bounds  # (minx, miny, maxx, maxy)
            all_bounds.append(bounds)

        if all_bounds:
            bounds_array = np.asarray(all_bounds, dtype=float)
            min_x = np.min(bounds_array[:, 0]) * 1e6
            min_y = np.min(bounds_array[:, 1]) * 1e6
            max_x = np.max(bounds_array[:, 2]) * 1e6
            max_y = np.max(bounds_array[:, 3]) * 1e6

            # Add margin
            margin = 0.1  # 10%
            width = max_x - min_x
            height = max_y - min_y
            margin_x = width * margin
            margin_y = height * margin

            ax.set_xlim(min_x - margin_x, max_x + margin_x)
            ax.set_ylim(min_y - margin_y, max_y + margin_y)

    def export(self, filepath: str, dpi: int | None = None) -> None:
        """
        Export figure to file.

        Args:
            filepath: Output file path (e.g., 'output.png', 'output.pdf')
            dpi: Resolution (overrides default)
        """
        fig = self.render()
        dpi = dpi or self.dpi
        fig.savefig(filepath, dpi=dpi, bbox_inches="tight")
        logger.info(f"Figure saved to {filepath}")
        plt.close(fig)

    def show(self) -> None:
        """Show the plot interactively."""
        self.render()
        plt.show()
