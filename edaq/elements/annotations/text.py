"""
Text annotation component.
"""

from edaq.core.component import Component
from edaq.core.parameters import Param


class Text(Component):
    """
    Text annotation for labeling.

    Adds text labels to the design for identification and documentation.

    Geometry Layers:
        - text: Text geometry (layer 10)

    Example:
        >>> design = Design()
        >>> text = design.add_component(
        ...     Text,
        ...     'T1',
        ...     text='Q1',
        ...     height='50um'
        ... )
    """

    # Text parameters
    text = Param("String", "Text to display", default="TEXT")
    height = Param("Length", "Text height", default="50um")

    def make(self) -> None:
        """Generate text geometry."""
        x0, y0 = self.pos_x, self.pos_y
        text_str = self.text
        height = self.height

        # Create simple text marker (placeholder - would need font rendering)
        # For now, just create a simple box as a placeholder
        from shapely.geometry import Polygon

        text_width = len(text_str) * height * 0.6

        text_box = Polygon(
            [(x0, y0), (x0 + text_width, y0), (x0 + text_width, y0 + height), (x0, y0 + height)]
        )

        self.add_geometry(text_box, layer="text")
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("center", (x0 + text_width / 2, y0 + height / 2))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Text annotations have no routing contacts; return origin only."""
        return {"origin": (self.pos_x, self.pos_y)}
