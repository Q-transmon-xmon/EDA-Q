"""
Launch pad component for chip I/O.

Provides connection between on-chip components and external measurement equipment.
"""

from shapely.geometry import Polygon

from edaq.core.component_types import Launcher
from edaq.core.parameters import Param


class LaunchPad(Launcher):
    """
    Launch pad for wire bonding or flip-chip connections.

    A large conductive pad with optional taper to CPW transmission line.

    Geometry Layers:
        - base_metal: Pad and taper
        - base_metal (subtract=True): Ground gaps

    Ports:
        - internal: Connection to on-chip circuitry
        - external: Connection to wire bond or bump

    Example:
        >>> design = Design()
        >>> pad = design.add_component(
        ...     LaunchPad,
        ...     'LP1',
        ...     pad_width='300um',
        ...     pad_length='400um',
        ...     taper_length='200um'
        ... )
    """

    # Pad geometry
    pad_width = Param("Length", "Width of launch pad", default="300um")
    pad_length = Param("Length", "Length of launch pad", default="400um")

    # Taper to CPW
    taper_length = Param("Length", "Length of taper section", default="200um")
    cpw_width = Param("Length", "CPW center conductor width", default="10um")
    cpw_gap = Param("Length", "CPW gap width", default="6um")

    # Ground gap
    ground_gap = Param("Length", "Gap to ground plane", default="50um")

    def make(self) -> None:
        """Generate launch pad geometry."""
        x0, y0 = self.pos_x, self.pos_y
        pad_w = self.pad_width
        pad_l = self.pad_length
        taper_l = self.taper_length
        cpw_w = self.cpw_width

        # Create main pad
        pad = Polygon(
            [
                (x0 - pad_w / 2, y0 - pad_l / 2),
                (x0 + pad_w / 2, y0 - pad_l / 2),
                (x0 + pad_w / 2, y0 + pad_l / 2),
                (x0 - pad_w / 2, y0 + pad_l / 2),
            ]
        )
        self.add_geometry(pad, layer="base_metal")

        # Create taper
        taper = Polygon(
            [
                (x0 - pad_w / 2, y0 + pad_l / 2),
                (x0 + pad_w / 2, y0 + pad_l / 2),
                (x0 + cpw_w / 2, y0 + pad_l / 2 + taper_l),
                (x0 - cpw_w / 2, y0 + pad_l / 2 + taper_l),
            ]
        )
        self.add_geometry(taper, layer="base_metal")

        # Ground gap
        gap_margin = self.ground_gap
        ground_gap = Polygon(
            [
                (x0 - pad_w / 2 - gap_margin, y0 - pad_l / 2 - gap_margin),
                (x0 + pad_w / 2 + gap_margin, y0 - pad_l / 2 - gap_margin),
                (x0 + cpw_w / 2 + gap_margin, y0 + pad_l / 2 + taper_l + gap_margin),
                (x0 - cpw_w / 2 - gap_margin, y0 + pad_l / 2 + taper_l + gap_margin),
            ]
        )
        self.add_geometry(ground_gap, layer="base_metal", subtract=True)

        # Ports
        cpw_g = self.cpw_gap
        self.add_port(
            "external",
            position=(x0, y0 - pad_l / 2),
            direction=270,  # pointing out
            width=pad_w,
            gap=gap_margin,
        )

        self.add_port(
            "internal",
            position=(x0, y0 + pad_l / 2 + taper_l),
            direction=90,  # pointing in
            width=cpw_w,
            gap=cpw_g,
        )

        # Reference points
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("pad_center", (x0, y0))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Return CPW attachment point on the chip side."""
        x0, y0 = self.pos_x, self.pos_y
        pad_l = self.pad_length
        taper_l = self.taper_length
        return {
            "cpw": (x0, y0 + pad_l / 2 + taper_l),
        }
