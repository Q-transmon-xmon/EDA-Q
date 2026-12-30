"""
Air bridge component for crossing transmission lines.

Used to cross over other structures without electrical contact.
"""

from shapely.geometry import Polygon

from edaq.core.component import Component
from edaq.core.parameters import Param


class AirBridge(Component):
    """
    Air bridge for crossing CPW lines.

    Provides a suspended bridge structure that crosses over
    ground planes or other conductors.

    Geometry Layers:
        - base_metal: Bridge pads
        - airbridge: Suspended bridge structure

    Ports:
        - port1: One end
        - port2: Other end

    Example:
        >>> design = Design()
        >>> bridge = design.add_component(
        ...     AirBridge,
        ...     'AB1',
        ...     bridge_length='100um',
        ...     pad_size='40um'
        ... )
    """

    # Bridge geometry
    bridge_length = Param("Length", "Length of bridge", default="100um")
    bridge_width = Param("Length", "Width of bridge", default="4um")

    # Pad geometry
    pad_size = Param("Length", "Size of connection pads", default="40um")

    # CPW parameters
    cpw_width = Param("Length", "CPW center conductor width", default="10um")
    cpw_gap = Param("Length", "CPW gap width", default="6um")

    def make(self) -> None:
        """Generate air bridge geometry."""
        x0, y0 = self.pos_x, self.pos_y
        bridge_l = self.bridge_length
        bridge_w = self.bridge_width
        pad_s = self.pad_size

        # Create pads at both ends (on base metal layer)
        pad1 = Polygon(
            [
                (x0 - bridge_l / 2 - pad_s / 2, y0 - pad_s / 2),
                (x0 - bridge_l / 2 + pad_s / 2, y0 - pad_s / 2),
                (x0 - bridge_l / 2 + pad_s / 2, y0 + pad_s / 2),
                (x0 - bridge_l / 2 - pad_s / 2, y0 + pad_s / 2),
            ]
        )
        self.add_geometry(pad1, layer="base_metal")

        pad2 = Polygon(
            [
                (x0 + bridge_l / 2 - pad_s / 2, y0 - pad_s / 2),
                (x0 + bridge_l / 2 + pad_s / 2, y0 - pad_s / 2),
                (x0 + bridge_l / 2 + pad_s / 2, y0 + pad_s / 2),
                (x0 + bridge_l / 2 - pad_s / 2, y0 + pad_s / 2),
            ]
        )
        self.add_geometry(pad2, layer="base_metal")

        # Create suspended bridge (on airbridge layer)
        bridge = Polygon(
            [
                (x0 - bridge_l / 2, y0 - bridge_w / 2),
                (x0 + bridge_l / 2, y0 - bridge_w / 2),
                (x0 + bridge_l / 2, y0 + bridge_w / 2),
                (x0 - bridge_l / 2, y0 + bridge_w / 2),
            ]
        )
        self.add_geometry(bridge, layer="airbridge")

        # Ports
        cpw_w = self.cpw_width
        cpw_g = self.cpw_gap

        self.add_port(
            "port1", position=(x0 - bridge_l / 2, y0), direction=180, width=cpw_w, gap=cpw_g
        )

        self.add_port(
            "port2", position=(x0 + bridge_l / 2, y0), direction=0, width=cpw_w, gap=cpw_g
        )

        # Reference points
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("center", (x0, y0))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Return bridge endpoints."""
        x0, y0 = self.pos_x, self.pos_y
        bridge_l = self.bridge_length
        return {
            "start": (x0 - bridge_l / 2, y0),
            "end": (x0 + bridge_l / 2, y0),
        }
