"""
Capacitive coupler for inter-qubit connections.

Provides tunable capacitive coupling between qubits.
"""

from shapely.geometry import Polygon

from edaq.core.component_types import Coupler
from edaq.core.parameters import Param


class CapacitiveCoupler(Coupler):
    """
    Capacitive coupler for connecting qubits.

    A simple interdigitated capacitor or finger capacitor design
    that provides capacitive coupling between two qubits.

    Geometry Layers:
        - base_metal: Coupler fingers
        - base_metal (subtract=True): Ground gaps

    Ports:
        - port1: Connection to first qubit
        - port2: Connection to second qubit

    Example:
        >>> design = Design()
        >>> coupler = design.add_component(
        ...     CapacitiveCoupler,
        ...     'C12',
        ...     pos_x='0mm',
        ...     pos_y='0mm',
        ...     finger_count=5,
        ...     finger_length='80um',
        ...     finger_width='10um',
        ...     finger_gap='6um'
        ... )
    """

    # Finger geometry
    finger_count = Param("Integer", "Number of finger pairs", default=5, bounds=(2, 20))
    finger_length = Param("Length", "Length of each finger", default="80um")
    finger_width = Param("Length", "Width of each finger", default="10um")
    finger_gap = Param("Length", "Gap between fingers", default="6um")

    # Connection pads
    pad_width = Param("Length", "Connection pad width", default="50um")
    pad_length = Param("Length", "Connection pad length", default="30um")

    # CPW parameters
    cpw_width = Param("Length", "CPW center conductor width", default="10um")
    cpw_gap = Param("Length", "CPW gap width", default="6um")

    # Orientation
    orientation = Param("Angle", "Orientation angle", default="0deg")

    def make(self) -> None:
        """Generate coupler geometry."""
        x0, y0 = self.pos_x, self.pos_y
        n = self.finger_count
        f_len = self.finger_length
        f_width = self.finger_width
        f_gap = self.finger_gap

        # Create interdigitated fingers
        fingers = self._create_fingers(x0, y0, n, f_len, f_width, f_gap)
        for finger in fingers:
            self.add_geometry(finger, layer="base_metal")

        # Create connection pads
        pad1, pad2 = self._create_connection_pads(x0, y0, n, f_len, f_width, f_gap)
        self.add_geometry(pad1, layer="base_metal")
        self.add_geometry(pad2, layer="base_metal")

        # Ground gaps
        ground_gap = self._create_ground_gap(x0, y0, n, f_len, f_width, f_gap)
        self.add_geometry(ground_gap, layer="base_metal", subtract=True)

        # Ports
        self._create_ports(x0, y0, n, f_len, f_width, f_gap)

        # Reference points
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("center", (x0, y0))

    def _create_fingers(
        self, x0: float, y0: float, n: int, f_len: float, f_width: float, f_gap: float
    ) -> list:
        """Create interdigitated fingers."""
        fingers = []
        pitch = f_width + f_gap

        # Total width
        total_width = n * 2 * pitch

        # Left side fingers (connected to port1)
        for i in range(n):
            x = x0 - total_width / 2 + i * 2 * pitch
            finger = Polygon(
                [
                    (x, y0 - f_len / 2),
                    (x + f_width, y0 - f_len / 2),
                    (x + f_width, y0 + f_len / 2),
                    (x, y0 + f_len / 2),
                ]
            )
            fingers.append(finger)

        # Right side fingers (connected to port2)
        for i in range(n):
            x = x0 - total_width / 2 + pitch + i * 2 * pitch
            finger = Polygon(
                [
                    (x, y0 - f_len / 2),
                    (x + f_width, y0 - f_len / 2),
                    (x + f_width, y0 + f_len / 2),
                    (x, y0 + f_len / 2),
                ]
            )
            fingers.append(finger)

        return fingers

    def _create_connection_pads(
        self, x0: float, y0: float, n: int, f_len: float, f_width: float, f_gap: float
    ) -> tuple[Polygon, Polygon]:
        """Create connection pads at ends."""
        pad_w = self.pad_width
        pad_l = self.pad_length
        pitch = f_width + f_gap
        total_width = n * 2 * pitch

        # Left pad (port1 side)
        pad1 = Polygon(
            [
                (x0 - total_width / 2 - pad_l, y0 - pad_w / 2),
                (x0 - total_width / 2, y0 - pad_w / 2),
                (x0 - total_width / 2, y0 + pad_w / 2),
                (x0 - total_width / 2 - pad_l, y0 + pad_w / 2),
            ]
        )

        # Right pad (port2 side)
        pad2 = Polygon(
            [
                (x0 + total_width / 2, y0 - pad_w / 2),
                (x0 + total_width / 2 + pad_l, y0 - pad_w / 2),
                (x0 + total_width / 2 + pad_l, y0 + pad_w / 2),
                (x0 + total_width / 2, y0 + pad_w / 2),
            ]
        )

        return pad1, pad2

    def _create_ground_gap(
        self, x0: float, y0: float, n: int, f_len: float, f_width: float, f_gap: float
    ) -> Polygon:
        """Create ground plane cutout."""
        pitch = f_width + f_gap
        total_width = n * 2 * pitch
        pad_l = self.pad_length
        margin = 20e-6  # 20um margin

        return Polygon(
            [
                (x0 - total_width / 2 - pad_l - margin, y0 - f_len / 2 - margin),
                (x0 + total_width / 2 + pad_l + margin, y0 - f_len / 2 - margin),
                (x0 + total_width / 2 + pad_l + margin, y0 + f_len / 2 + margin),
                (x0 - total_width / 2 - pad_l - margin, y0 + f_len / 2 + margin),
            ]
        )

    def _create_ports(
        self, x0: float, y0: float, n: int, f_len: float, f_width: float, f_gap: float
    ) -> None:
        """Create ports."""
        cpw_w = self.cpw_width
        cpw_g = self.cpw_gap
        pitch = f_width + f_gap
        total_width = n * 2 * pitch
        pad_l = self.pad_length

        # Port 1 (left side)
        self.add_port(
            "port1",
            position=(x0 - total_width / 2 - pad_l, y0),
            direction=180,
            width=cpw_w,
            gap=cpw_g,
        )

        # Port 2 (right side)
        self.add_port(
            "port2",
            position=(x0 + total_width / 2 + pad_l, y0),
            direction=0,
            width=cpw_w,
            gap=cpw_g,
        )

    def estimate_capacitance(self) -> float:
        """
        Estimate coupling capacitance (rough approximation).

        Uses a parallel-plate model over the finger footprint. For fingers
        of length ``L`` and in-plane width ``w`` separated by ``g``, each
        facing gap contributes ``eps_eff * eps_0 * (L * w) / g``, and an
        n-pair interdigitated set has ``2 * n - 1`` such gaps.

        Returns:
            Capacitance in Farads

        Note:
            This is an order-of-magnitude estimate only. The parallel-plate
            form ignores coplanar fringing fields, which dominate for a
            planar interdigitated coupler, so real values can differ by a
            factor of a few. Use EM simulation (e.g. the HFSS renderer) for
            design-accurate numbers.
        """
        n = self.finger_count
        f_len = self.finger_length
        f_width = self.finger_width
        f_gap = self.finger_gap

        # Parallel plate approximation
        epsilon_0 = 8.854e-12  # F/m
        # Effective permittivity: geometry sits half in substrate, half in air
        epsilon_eff = (1 + 11.7) / 2  # ~6.35 for Si/sapphire + vacuum

        # Finger footprint area
        area_per_gap = f_len * f_width

        # Number of facing gaps in an interdigitated finger set
        n_gaps = max(2 * n - 1, 1)

        return float(n_gaps * epsilon_0 * epsilon_eff * area_per_gap / f_gap)

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return coupler contact points.

        The interdigitated coupler is oriented horizontally by default:
          - qubit_A: outer edge of the left connection pad
          - qubit_B: outer edge of the right connection pad

        Returns:
            Dictionary of contact point names to (x, y) in meters.
        """
        x0, y0 = self.pos_x, self.pos_y
        n = self.finger_count
        f_width = self.finger_width
        f_gap = self.finger_gap
        pad_l = self.pad_length

        pitch = f_width + f_gap
        total_width = n * 2 * pitch

        return {
            "qubit_A": (x0 - total_width / 2 - pad_l, y0),
            "qubit_B": (x0 + total_width / 2 + pad_l, y0),
        }
