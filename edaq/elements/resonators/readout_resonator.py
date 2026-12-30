"""
Readout resonator component.

Couples to a qubit for dispersive readout in circuit QED architecture.
"""

import numpy as np
from shapely.geometry import LineString, Polygon

from edaq.core.component_types import Resonator
from edaq.core.parameters import Param


class ReadoutResonator(Resonator):
    """
    Quarter-wave coplanar waveguide resonator for qubit readout.

    The readout resonator is capacitively coupled to a qubit and used
    for dispersive readout. It's typically a λ/4 CPW resonator.

    Geometry Layers:
        - base_metal: Resonator trace
        - base_metal (subtract=True): Ground gaps

    Ports:
        - input: Coupling to feedline
        - qubit: Coupling to qubit

    Example:
        >>> design = Design()
        >>> res = design.add_component(
        ...     ReadoutResonator,
        ...     'R1',
        ...     resonance_freq='7GHz',
        ...     coupling_Q=5000,
        ...     width='10um',
        ...     gap='6um'
        ... )
    """

    # Resonator parameters
    resonance_freq = Param("Frequency", "Target resonance frequency", default="7GHz")
    coupling_Q = Param(  # noqa: N815 - public parameter compatibility
        "Float", "External coupling quality factor", default=5000.0
    )

    # CPW geometry
    width = Param("Length", "Center conductor width", default="10um")
    gap = Param("Length", "Gap to ground", default="6um")

    # Coupling capacitor to feedline
    coupling_gap = Param("Length", "Coupling gap to feedline", default="10um")
    coupling_length = Param("Length", "Coupling finger length", default="100um")

    # Physical layout
    start_point = Param("List", "Starting point (x, y)", default=[0, 0])
    direction = Param("Angle", "Initial direction", default="90deg")

    # Resonator type
    meandered = Param("Boolean", "Use meandered geometry", default=True)
    meander_width = Param("Length", "Width of meander section", default="200um")

    def make(self) -> None:
        """Generate resonator geometry."""
        w = self.width
        g = self.gap
        start = tuple(self.start_point)

        # Calculate required length from frequency
        target_length = self._calculate_length_from_frequency()

        # Generate resonator path
        if self.meandered:
            path_points = self._generate_meandered_resonator(start, target_length)
        else:
            path_points = self._generate_straight_resonator(start, target_length)

        # Create resonator trace
        resonator_line = LineString(path_points)
        resonator_trace = resonator_line.buffer(w / 2, cap_style=1)  # Flat cap at open end
        self.add_geometry(resonator_trace, layer="base_metal")

        # Create ground gaps
        ground_gap = resonator_line.buffer(w / 2 + g, cap_style=1)
        self.add_geometry(ground_gap, layer="base_metal", subtract=True)

        # Create coupling capacitor
        coupling_cap = self._create_coupling_capacitor(start)
        self.add_geometry(coupling_cap, layer="base_metal")

        # Create ports
        self._create_ports(start, path_points)

        # Reference points
        self.add_refpoint("start", start)
        self.add_refpoint("end", path_points[-1])

    def _calculate_length_from_frequency(self) -> float:
        """
        Calculate required resonator length from frequency.

        Uses a half-wave (λ/2) resonator model to match scpd/QF36 design.
        L = c / (2 * f * sqrt(ε_eff))

        ε_eff = 6.345 from scpd design.toml (targets.effective_permittivity).
        """
        c = 3e8
        f = self.resonance_freq
        epsilon_eff = 6.345

        return float(c / (2 * f * np.sqrt(epsilon_eff)))

    def _generate_straight_resonator(self, start: tuple[float, float], length: float) -> list:
        """Generate straight resonator path."""
        angle = np.radians(self.direction)
        end_x = start[0] + length * np.cos(angle)
        end_y = start[1] + length * np.sin(angle)

        return [start, (end_x, end_y)]

    def _generate_meandered_resonator(
        self, start: tuple[float, float], target_length: float
    ) -> list:
        """
        Generate meandered resonator path to fit target length.

        Creates a compact serpentine pattern.
        """
        meander_w = self.meander_width
        w = self.width
        g = self.gap

        # Spacing between meander lines
        spacing = 2 * (w + g) + 10e-6  # Add 10um clearance

        points = [start]
        x, y = start
        current_length = 0
        direction = 1  # 1 for right, -1 for left

        while current_length < target_length:
            # Remaining length
            remaining = target_length - current_length

            if remaining < meander_w:
                # Final segment
                x += remaining * direction
                points.append((x, y))
                break

            # Horizontal segment
            x += meander_w * direction
            points.append((x, y))
            current_length += meander_w

            if current_length >= target_length:
                break

            # Vertical segment (go up)
            y += spacing
            points.append((x, y))
            current_length += spacing

            # Flip direction
            direction *= -1

        return points

    def _create_coupling_capacitor(self, start: tuple[float, float]) -> Polygon:
        """
        Create coupling capacitor to feedline.

        Returns a small finger extending from the resonator start.
        """
        w = self.width
        coupling_len = self.coupling_length

        # Coupling finger (extends backward from start)
        angle = np.radians(self.direction)
        dx = -coupling_len * np.cos(angle)
        dy = -coupling_len * np.sin(angle)

        # Perpendicular direction for width
        perp_dx = -dy / coupling_len * w / 2
        perp_dy = dx / coupling_len * w / 2

        finger_start_x = start[0]
        finger_start_y = start[1]
        finger_end_x = start[0] + dx
        finger_end_y = start[1] + dy

        return Polygon(
            [
                (finger_start_x - perp_dx, finger_start_y - perp_dy),
                (finger_start_x + perp_dx, finger_start_y + perp_dy),
                (finger_end_x + perp_dx, finger_end_y + perp_dy),
                (finger_end_x - perp_dx, finger_end_y - perp_dy),
            ]
        )

    def _create_ports(self, start: tuple[float, float], path_points: list) -> None:
        """Create ports for connections."""
        w = self.width
        g = self.gap

        # Input port (at coupling capacitor)
        angle_start = self.direction
        self.add_port("input", position=start, direction=angle_start - 180, width=w, gap=g)

        # Qubit coupling port (at open end)
        end = path_points[-1]
        # Calculate direction at end
        if len(path_points) > 1:
            dx = path_points[-1][0] - path_points[-2][0]
            dy = path_points[-1][1] - path_points[-2][1]
            angle_end = np.degrees(np.arctan2(dy, dx))
        else:
            angle_end = self.direction

        self.add_port("qubit", position=end, direction=angle_end, width=w, gap=g)

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Return resonator endpoints: input (feedline) and output (qubit)."""
        start = tuple(self.start_point)
        target_length = self._calculate_length_from_frequency()

        if self.meandered:
            path_points = self._generate_meandered_resonator(start, target_length)
        else:
            path_points = self._generate_straight_resonator(start, target_length)

        end = path_points[-1]
        return {
            "input": tuple(start),
            "output": tuple(end),
        }

    def get_actual_length(self) -> float:
        """Calculate actual physical length of resonator."""
        start = tuple(self.start_point)
        target_length = self._calculate_length_from_frequency()

        if self.meandered:
            path_points = self._generate_meandered_resonator(start, target_length)
        else:
            path_points = self._generate_straight_resonator(start, target_length)

        total_length = 0
        for i in range(len(path_points) - 1):
            dx = path_points[i + 1][0] - path_points[i][0]
            dy = path_points[i + 1][1] - path_points[i][1]
            total_length += np.sqrt(dx**2 + dy**2)

        return total_length
