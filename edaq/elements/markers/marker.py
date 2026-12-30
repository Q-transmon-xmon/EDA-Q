"""
Marker components for alignment and identification.
"""

from shapely.geometry import Polygon

from edaq.core.component import Component
from edaq.core.parameters import Param


class Marker(Component):
    """
    Alignment marker for lithography and inspection.

    Provides fiducial marks for:
    - Wafer alignment
    - Layer-to-layer registration
    - Inspection and measurement

    Geometry Layers:
        - base_metal: Marker pattern

    Example:
        >>> design = Design()
        >>> marker = design.add_component(
        ...     Marker,
        ...     'M1',
        ...     marker_type='cross',
        ...     size='200um'
        ... )
    """

    # Marker parameters
    marker_type = Param(
        "String", "Type of marker", default="cross", choices=["cross", "box", "vernier"]
    )
    size = Param("Length", "Marker size", default="200um")
    line_width = Param("Length", "Line width", default="5um")

    def make(self) -> None:
        """Generate marker geometry."""
        x0, y0 = self.pos_x, self.pos_y
        size = self.size
        width = self.line_width
        marker_type = self.marker_type

        if marker_type == "cross":
            geom = self._create_cross_marker(x0, y0, size, width)
        elif marker_type == "box":
            geom = self._create_box_marker(x0, y0, size, width)
        elif marker_type == "vernier":
            geom = self._create_vernier_marker(x0, y0, size, width)
        else:
            geom = self._create_cross_marker(x0, y0, size, width)

        self.add_geometry(geom, layer="base_metal")
        self.add_refpoint("origin", (x0, y0))

    def _create_cross_marker(self, x: float, y: float, size: float, width: float) -> Polygon:
        """Create cross-shaped marker."""
        # Horizontal bar
        h_bar = Polygon(
            [
                (x - size / 2, y - width / 2),
                (x + size / 2, y - width / 2),
                (x + size / 2, y + width / 2),
                (x - size / 2, y + width / 2),
            ]
        )

        # Vertical bar
        v_bar = Polygon(
            [
                (x - width / 2, y - size / 2),
                (x + width / 2, y - size / 2),
                (x + width / 2, y + size / 2),
                (x - width / 2, y + size / 2),
            ]
        )

        from shapely.ops import unary_union

        return unary_union([h_bar, v_bar])

    def _create_box_marker(self, x: float, y: float, size: float, width: float) -> Polygon:
        """Create box-shaped marker."""
        outer = Polygon(
            [
                (x - size / 2, y - size / 2),
                (x + size / 2, y - size / 2),
                (x + size / 2, y + size / 2),
                (x - size / 2, y + size / 2),
            ]
        )

        inner = Polygon(
            [
                (x - size / 2 + width, y - size / 2 + width),
                (x + size / 2 - width, y - size / 2 + width),
                (x + size / 2 - width, y + size / 2 - width),
                (x - size / 2 + width, y + size / 2 - width),
            ]
        )

        return outer.difference(inner)

    def _create_vernier_marker(self, x: float, y: float, size: float, width: float) -> Polygon:
        """Create vernier scale marker."""
        # Simplified vernier - just a cross with ticks
        return self._create_cross_marker(x, y, size, width)

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Markers have no routing contacts; return origin only."""
        return {"origin": (self.pos_x, self.pos_y)}
