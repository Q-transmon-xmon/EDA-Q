"""
Xmon qubit component - cross-shaped design.

The Xmon is a variant of the transmon with a cross-shaped geometry,
offering better control and coupling characteristics.
"""

from shapely.geometry import Polygon
from shapely.ops import unary_union

from edaq.core.component_types import Qubit
from edaq.core.parameters import Param


class Xmon(Qubit):
    """
    Xmon qubit with cross-shaped capacitor design.

    The Xmon uses a cross (plus-sign) geometry instead of rectangular pads,
    providing four symmetric arms for coupling and control. This design offers
    improved coupling uniformity and reduced cross-talk.

    Geometry Layers:
        - base_metal: Cross-shaped capacitor
        - junction: Josephson junction at center
        - base_metal (subtract=True): Ground plane cutout

    Ports:
        - control_N/E/S/W: Four symmetric control/coupling ports

    Example:
        >>> design = Design()
        >>> xmon = design.add_component(
        ...     Xmon,
        ...     'Q1',
        ...     arm_length='200um',
        ...     arm_width='40um',
        ...     center_size='60um'
        ... )
    """

    # Cross geometry
    arm_length = Param("Length", "Length of each cross arm", default="200um")
    arm_width = Param("Length", "Width of each cross arm", default="40um")
    center_size = Param("Length", "Size of center square", default="60um")

    # Josephson junction
    jj_width = Param("Length", "Josephson junction width", default="200nm")
    jj_length = Param("Length", "Junction finger length", default="5um")

    # CPW parameters
    cpw_width = Param("Length", "CPW center conductor width", default="10um")
    cpw_gap = Param("Length", "CPW gap width", default="6um")
    cpw_extension = Param("Length", "CPW extension from arm tip", default="50um")

    # Ground plane cutout
    subtract_margin = Param("Length", "Margin for ground plane cutout", default="30um")

    def make(self) -> None:
        """Generate Xmon geometry."""
        x0, y0 = self.pos_x, self.pos_y
        arm_l = self.arm_length
        arm_w = self.arm_width
        center = self.center_size

        # Create cross shape (center + 4 arms)
        cross = self._create_cross(x0, y0, arm_l, arm_w, center)
        self.add_geometry(cross, layer="base_metal")

        # Create Josephson junction at center
        junction = self._create_junction(x0, y0)
        self.add_geometry(junction, layer="junction")

        # Ground plane cutout
        cutout = self._create_ground_cutout(x0, y0, arm_l, arm_w, center)
        self.add_geometry(cutout, layer="base_metal", subtract=True)

        # Create ports
        self._create_ports(x0, y0, arm_l, arm_w, center)

        # Reference points
        self._create_refpoints(x0, y0, arm_l, center)

    def _create_cross(
        self, x0: float, y0: float, arm_l: float, arm_w: float, center: float
    ) -> Polygon:
        """
        Create cross-shaped geometry.

        Returns a single polygon representing the cross (center + 4 arms).
        """
        # Center square
        center_square = Polygon(
            [
                (x0 - center / 2, y0 - center / 2),
                (x0 + center / 2, y0 - center / 2),
                (x0 + center / 2, y0 + center / 2),
                (x0 - center / 2, y0 + center / 2),
            ]
        )

        # North arm
        north_arm = Polygon(
            [
                (x0 - arm_w / 2, y0 + center / 2),
                (x0 + arm_w / 2, y0 + center / 2),
                (x0 + arm_w / 2, y0 + center / 2 + arm_l),
                (x0 - arm_w / 2, y0 + center / 2 + arm_l),
            ]
        )

        # East arm
        east_arm = Polygon(
            [
                (x0 + center / 2, y0 - arm_w / 2),
                (x0 + center / 2 + arm_l, y0 - arm_w / 2),
                (x0 + center / 2 + arm_l, y0 + arm_w / 2),
                (x0 + center / 2, y0 + arm_w / 2),
            ]
        )

        # South arm
        south_arm = Polygon(
            [
                (x0 - arm_w / 2, y0 - center / 2 - arm_l),
                (x0 + arm_w / 2, y0 - center / 2 - arm_l),
                (x0 + arm_w / 2, y0 - center / 2),
                (x0 - arm_w / 2, y0 - center / 2),
            ]
        )

        # West arm
        west_arm = Polygon(
            [
                (x0 - center / 2 - arm_l, y0 - arm_w / 2),
                (x0 - center / 2, y0 - arm_w / 2),
                (x0 - center / 2, y0 + arm_w / 2),
                (x0 - center / 2 - arm_l, y0 + arm_w / 2),
            ]
        )

        # Union all parts
        return unary_union([center_square, north_arm, east_arm, south_arm, west_arm])

    def _create_junction(self, x0: float, y0: float) -> Polygon:
        """Create Josephson junction at center."""
        jj_w = self.jj_width
        jj_l = self.jj_length

        # Simple rectangular junction for now
        return Polygon(
            [
                (x0 - jj_w / 2, y0 - jj_l / 2),
                (x0 + jj_w / 2, y0 - jj_l / 2),
                (x0 + jj_w / 2, y0 + jj_l / 2),
                (x0 - jj_w / 2, y0 + jj_l / 2),
            ]
        )

    def _create_ground_cutout(
        self, x0: float, y0: float, arm_l: float, arm_w: float, center: float
    ) -> Polygon:
        """Create ground plane cutout."""
        margin = self.subtract_margin
        total_size = center + 2 * arm_l + 2 * margin

        return Polygon(
            [
                (x0 - total_size / 2, y0 - total_size / 2),
                (x0 + total_size / 2, y0 - total_size / 2),
                (x0 + total_size / 2, y0 + total_size / 2),
                (x0 - total_size / 2, y0 + total_size / 2),
            ]
        )

    def _create_ports(
        self, x0: float, y0: float, arm_l: float, arm_w: float, center: float
    ) -> None:
        """Define connection ports at arm tips."""
        cpw_w = self.cpw_width
        cpw_g = self.cpw_gap
        cpw_ext = self.cpw_extension

        port_distance = center / 2 + arm_l + cpw_ext

        # Four symmetric ports
        self.add_port(
            "control_N", position=(x0, y0 + port_distance), direction=90, width=cpw_w, gap=cpw_g
        )

        self.add_port(
            "control_E", position=(x0 + port_distance, y0), direction=0, width=cpw_w, gap=cpw_g
        )

        self.add_port(
            "control_S", position=(x0, y0 - port_distance), direction=270, width=cpw_w, gap=cpw_g
        )

        self.add_port(
            "control_W", position=(x0 - port_distance, y0), direction=180, width=cpw_w, gap=cpw_g
        )

    def _create_refpoints(self, x0: float, y0: float, arm_l: float, center: float) -> None:
        """Define reference points."""
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("junction", (x0, y0))

        # Arm tip positions
        arm_tip_distance = center / 2 + arm_l
        self.add_refpoint("arm_N_tip", (x0, y0 + arm_tip_distance))
        self.add_refpoint("arm_E_tip", (x0 + arm_tip_distance, y0))
        self.add_refpoint("arm_S_tip", (x0, y0 - arm_tip_distance))
        self.add_refpoint("arm_W_tip", (x0 - arm_tip_distance, y0))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return routing contact points for the Xmon.

        The Xmon has four symmetric arms. By convention:
          - readout: North arm tip (connects to readout resonator)
          - drive:   East arm tip  (microwave drive line)
          - flux:    center        (DC flux bias, if tunable)
          - coupler_S: South arm tip
          - coupler_W: West arm tip

        Returns:
            Dictionary of contact point names to (x, y) in meters.
        """
        x0, y0 = self.pos_x, self.pos_y
        arm_tip = self.center_size / 2 + self.arm_length

        return {
            "readout": (x0, y0 + arm_tip),
            "drive": (x0 + arm_tip, y0),
            "flux": (x0, y0),
            "coupler_S": (x0, y0 - arm_tip),
            "coupler_W": (x0 - arm_tip, y0),
        }
