"""
Coplanar waveguide (CPW) transmission line component.

CPW is the standard transmission line geometry for superconducting
quantum circuits, consisting of a center conductor with ground planes
on either side.
"""

import numpy as np
from shapely.geometry import LineString

from edaq.core.component_types import TransmissionLine
from edaq.core.parameters import Param


class CPW(TransmissionLine):
    """
    Coplanar waveguide transmission line.

    A CPW consists of a center conductor trace with ground planes on both
    sides. This is the standard transmission line for superconducting circuits.

    Geometry Layers:
        - base_metal: Center conductor trace
        - base_metal (subtract=True): Ground gaps on both sides

    Ports:
        - start: Input port
        - end: Output port

    Example:
        >>> design = Design()
        >>> cpw = design.add_component(
        ...     CPW,
        ...     'TL1',
        ...     start_point=(0, 0),
        ...     end_point=(1e-3, 0),
        ...     width='10um',
        ...     gap='6um'
        ... )
    """

    # Transmission line parameters
    width = Param("Length", "Center conductor width", default="10um")
    gap = Param("Length", "Gap to ground plane", default="6um")

    # Path definition
    start_point = Param("List", "Starting point (x, y) in meters", default=[0, 0])
    end_point = Param("List", "Ending point (x, y) in meters", default=[1e-3, 0])

    # Optional meandering for frequency tuning
    meander = Param("Boolean", "Enable meandering", default=False)
    meander_amplitude = Param("Length", "Meander amplitude", default="50um")
    meander_period = Param("Length", "Meander period", default="100um")

    # Termination
    open_end = Param("Boolean", "Open-ended (vs connected)", default=False)

    def make(self) -> None:
        """Generate CPW geometry."""
        w = self.width
        g = self.gap

        # Get start and end points
        start = tuple(self.start_point)
        end = tuple(self.end_point)

        # Generate path
        if self.meander:
            path_points = self._generate_meandered_path(start, end)
        else:
            path_points = [start, end]

        # Create center conductor
        center_line = LineString(path_points)
        center_conductor = center_line.buffer(w / 2, cap_style=2 if not self.open_end else 1)
        self.add_geometry(center_conductor, layer="base_metal")

        # Create ground gaps (subtract regions)
        gap_width = g
        ground_gap = center_line.buffer(w / 2 + gap_width, cap_style=2)
        self.add_geometry(ground_gap, layer="base_metal", subtract=True)

        # Create ports
        self._create_ports(start, end, path_points)

        # Reference points
        self.add_refpoint("start", start)
        self.add_refpoint("end", end)
        mid_point = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        self.add_refpoint("midpoint", mid_point)

    def _generate_meandered_path(
        self, start: tuple[float, float], end: tuple[float, float]
    ) -> list[tuple[float, float]]:
        """
        Generate meandered path between start and end.

        Args:
            start: Starting point (x, y)
            end: Ending point (x, y)

        Returns:
            List of points forming the meandered path
        """
        amp = self.meander_amplitude
        period = self.meander_period

        # Calculate straight-line distance
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        length = np.sqrt(dx**2 + dy**2)

        # Direction vector
        dir_x = dx / length
        dir_y = dy / length

        # Perpendicular vector (for meander offset)
        perp_x = -dir_y
        perp_y = dir_x

        # Generate points along the path
        points = [start]
        current_length = 0
        phase = 0.0

        while current_length < length:
            current_length += period / 4
            if current_length > length:
                break

            phase += np.pi / 2
            offset = amp * np.sin(phase)

            x = start[0] + dir_x * current_length + perp_x * offset
            y = start[1] + dir_y * current_length + perp_y * offset
            points.append((x, y))

        points.append(end)
        return points

    def _create_ports(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        path_points: list[tuple[float, float]],
    ) -> None:
        """Create ports at start and end."""
        w = self.width
        g = self.gap

        # Calculate direction at start
        if len(path_points) > 1:
            dx_start = path_points[1][0] - path_points[0][0]
            dy_start = path_points[1][1] - path_points[0][1]
            angle_start = np.degrees(np.arctan2(dy_start, dx_start))

            # Direction at end
            dx_end = path_points[-1][0] - path_points[-2][0]
            dy_end = path_points[-1][1] - path_points[-2][1]
            angle_end = np.degrees(np.arctan2(dy_end, dx_end))
        else:
            angle_start = 0
            angle_end = 0

        self.add_port("start", position=start, direction=angle_start, width=w, gap=g)
        self.add_port("end", position=end, direction=angle_end, width=w, gap=g)

    def get_length(self) -> float:
        """
        Calculate total transmission line length.

        Returns:
            Length in meters
        """
        start = tuple(self.start_point)
        end = tuple(self.end_point)

        if self.meander:
            path_points = self._generate_meandered_path(start, end)
            total_length = 0
            for i in range(len(path_points) - 1):
                dx = path_points[i + 1][0] - path_points[i][0]
                dy = path_points[i + 1][1] - path_points[i][1]
                total_length += np.sqrt(dx**2 + dy**2)
            return total_length
        else:
            dx = end[0] - start[0]
            dy = end[1] - start[1]
            return float(np.sqrt(dx**2 + dy**2))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return transmission line endpoints.

        Required keys:
            - "start": Starting point
            - "end": Ending point

        Returns:
            Dictionary of contact point names to (x, y) coordinates in meters.
        """
        return {
            "start": tuple(self.start_point),
            "end": tuple(self.end_point),
        }
