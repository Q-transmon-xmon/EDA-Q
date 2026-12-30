"""
Simple rectangle component for testing the new architecture.
"""

from shapely.geometry import Polygon

from edaq.core.component import Component
from edaq.core.parameters import Param


class Rectangle(Component):
    """
    Simple rectangular component for testing.

    This is a minimal example showing how to create a component
    in the new EDA-Q v4 architecture.

    Example:
        >>> design = Design()
        >>> rect = design.add_component(
        ...     Rectangle,
        ...     'R1',
        ...     width='100um',
        ...     height='50um'
        ... )
    """

    # Parameter definitions
    width = Param("Length", "Rectangle width", default="100um")
    height = Param("Length", "Rectangle height", default="50um")

    def make(self) -> None:
        """Generate rectangle geometry."""
        # Get parsed parameters (already in SI units - meters)
        w = self.width
        h = self.height
        x0 = self.pos_x
        y0 = self.pos_y

        # Create rectangle polygon
        rect = Polygon(
            [
                (x0 - w / 2, y0 - h / 2),
                (x0 + w / 2, y0 - h / 2),
                (x0 + w / 2, y0 + h / 2),
                (x0 - w / 2, y0 + h / 2),
            ]
        )

        # Add to design
        self.add_geometry(rect, layer="base_metal")

        # Add reference points
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("center", (x0, y0))

        # Add ports (optional)
        self.add_port("top", (x0, y0 + h / 2), direction=90)
        self.add_port("right", (x0 + w / 2, y0), direction=0)
        self.add_port("bottom", (x0, y0 - h / 2), direction=270)
        self.add_port("left", (x0 - w / 2, y0), direction=180)

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Return edge midpoints as contact points."""
        x0, y0 = self.pos_x, self.pos_y
        w, h = self.width, self.height
        return {
            "top": (x0, y0 + h / 2),
            "right": (x0 + w / 2, y0),
            "bottom": (x0, y0 - h / 2),
            "left": (x0 - w / 2, y0),
        }
