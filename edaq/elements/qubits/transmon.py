"""
Transmon qubit component with pocket design.

This is the reference implementation showing the full power of the new
EDA-Q v4.0 architecture.
"""

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from edaq.core.component_types import Qubit
from edaq.core.parameters import Param


class Transmon(Qubit):
    """
    Transmon qubit with rectangular capacitor pads and Josephson junction.

    The transmon consists of two large capacitor pads separated by a small gap,
    with a Josephson junction bridging the gap. Optional coupling pads on four
    sides enable connections to other qubits or resonators.

    Geometry Layers:
        - base_metal: Capacitor pads and coupling pads
        - junction: Josephson junction
        - base_metal (subtract=True): Ground plane cutout

    Contact Points (via get_contact_points()):
        - drive: East side, for microwave drive line
        - flux: Center, for DC flux bias (if tunable)
        - readout: North side, for readout resonator coupling
        - coupler_N/E/S/W: Coupling pads (included only if topology specifies neighbors)

    Example:
        >>> design = Design()
        >>> q1 = design.add_component(
        ...     Transmon,
        ...     'Q1',
        ...     pos_x='0mm',
        ...     pos_y='0mm',
        ...     pad_width='400um',
        ...     pad_height='200um',
        ...     pad_gap='30um',
        ...     jj_width='200nm'
        ... )
        >>> points = q1.get_contact_points()
        >>> points['drive']  # (x, y) in meters
    """

    # Main pad geometry
    pad_width = Param("Length", "Width of each capacitor pad", default="455um")
    pad_height = Param("Length", "Height of each capacitor pad", default="200um")
    pad_gap = Param("Length", "Gap between the two pads", default="30um")
    corner_radius = Param("Length", "Pad corner radius (0 = sharp)", default="10um")

    # Josephson junction / SQUID
    jj_width = Param("Length", "Josephson junction width", default="200nm")
    jj_length = Param("Length", "Josephson junction finger overlap", default="100nm")
    jj_pad_width = Param("Length", "JJ pad width", default="3um")
    jj_pad_gap = Param("Length", "Gap between JJ pads", default="2um")
    squid_spacing = Param("Length", "SQUID junction separation (0 = single JJ)", default="0um")

    # Coupling pads (for inter-qubit connections)
    coupling_pad_width = Param("Length", "Coupling pad width", default="125um")
    coupling_pad_height = Param("Length", "Coupling pad height", default="30um")
    coupling_pad_gap = Param("Length", "Gap between main pad and coupling pad", default="15um")

    # CPW feed line parameters (deprecated - should use CPW_TYPES from router)
    cpw_width = Param("Length", "CPW center conductor width", default="10um")
    cpw_gap = Param("Length", "CPW ground gap", default="6um")
    cpw_extension = Param("Length", "CPW stub extension from pad", default="100um")

    # Control line distances (deprecated - router should compute these)
    control_distance_E = Param(  # noqa: N815 - public parameter compatibility
        "Length", "Control line distance (East)", default="10um"
    )
    control_distance_W = Param(  # noqa: N815 - public parameter compatibility
        "Length", "Control line distance (West)", default="10um"
    )

    # Ground plane cutout
    subtract_gap = Param("Length", "Margin around qubit for ground cutout", default="20um")

    def __init__(self, design, id, name, **options):
        """Initialize Transmon qubit.

        Args:
            design: Parent design
            id: Component ID
            name: Component name
            **options: Parameter overrides, including optional 'neighbors' key
        """
        # Extract neighbors before passing to parent (not a Param)
        self._neighbors = options.pop("neighbors", [])
        super().__init__(design, id, name, **options)

    def make(self) -> None:
        """Generate transmon geometry."""
        w = self.pad_width
        h = self.pad_height
        g = self.pad_gap
        x0, y0 = self.pos_x, self.pos_y

        # Two capacitor pads stacked vertically (standard transmon orientation)
        bottom_pad = self._create_pad(x0, y0 - h / 2 - g / 2, w, h)
        top_pad = self._create_pad(x0, y0 + h / 2 + g / 2, w, h)

        self.add_geometry(bottom_pad, layer="base_metal")
        self.add_geometry(top_pad, layer="base_metal")

        # Junction bridges the vertical gap at center
        junction_geom = self._create_junction(x0, y0, g)
        self.add_geometry(junction_geom, layer="junction")

        # Coupling pads on four sides (topology-driven)
        self._create_coupling_pads(x0, y0, w, h, g)

        # Ground plane cutout
        cutout = self._create_ground_cutout(x0, y0, w, h, g)
        self.add_geometry(cutout, layer="base_metal", subtract=True)

        # Ports and reference points
        self._create_ports(x0, y0, w, h, g)
        self._create_refpoints(x0, y0, w, h, g)

    def _create_pad(self, x_center: float, y_center: float, width: float, height: float) -> Polygon:
        """Create rectangular capacitor pad with optional rounded corners."""
        r = self.corner_radius
        if r <= 0:
            return Polygon(
                [
                    (x_center - width / 2, y_center - height / 2),
                    (x_center + width / 2, y_center - height / 2),
                    (x_center + width / 2, y_center + height / 2),
                    (x_center - width / 2, y_center + height / 2),
                ]
            )
        # Approximate rounded rectangle with 8-point arc at each corner
        r = min(r, width / 2, height / 2)
        pts = []
        corners = [
            (x_center + width / 2 - r, y_center + height / 2 - r, 0),
            (x_center - width / 2 + r, y_center + height / 2 - r, 90),
            (x_center - width / 2 + r, y_center - height / 2 + r, 180),
            (x_center + width / 2 - r, y_center - height / 2 + r, 270),
        ]
        for cx, cy, start_deg in corners:
            for i in range(9):
                angle = np.radians(start_deg + i * 90 / 8)
                pts.append((cx + r * np.cos(angle), cy + r * np.sin(angle)))
        return Polygon(pts)

    def _create_junction(self, x0: float, y0: float, pad_gap: float) -> Polygon:
        """
        Create Josephson junction(s) with Manhattan geometry (vertical orientation).

        When squid_spacing > 0, two junctions are placed at ±squid_spacing/2
        along x (SQUID geometry, as in scpd QF36). Each junction consists of
        two fingers growing from the inner pad edges toward the centre.

        Args:
            x0, y0: Center position
            pad_gap: Vertical separation between the two pads
        """
        spacing = self.squid_spacing
        offsets = [-spacing / 2, spacing / 2] if spacing > 0 else [0.0]

        parts = []
        for dx in offsets:
            parts.append(self._single_junction(x0 + dx, y0, pad_gap))
        return unary_union(parts)

    def _single_junction(self, x0: float, y0: float, pad_gap: float) -> Polygon:
        """One Manhattan junction finger pair centred at (x0, y0)."""
        jj_l = self.jj_length
        pad_w = self.jj_pad_width
        barrier = self.jj_pad_gap

        top_edge = y0 + pad_gap / 2
        bottom_edge = y0 - pad_gap / 2

        bottom_finger = Polygon(
            [
                (x0 - jj_l / 2, bottom_edge - pad_w),
                (x0 + jj_l / 2, bottom_edge - pad_w),
                (x0 + jj_l / 2, y0 - barrier / 2),
                (x0 - jj_l / 2, y0 - barrier / 2),
            ]
        )
        top_finger = Polygon(
            [
                (x0 - jj_l / 2, y0 + barrier / 2),
                (x0 + jj_l / 2, y0 + barrier / 2),
                (x0 + jj_l / 2, top_edge + pad_w),
                (x0 - jj_l / 2, top_edge + pad_w),
            ]
        )
        return unary_union([bottom_finger, top_finger])

    def _create_coupling_pads(self, x0, y0, w, h, g):
        """
        Create coupling pads on sides where topology specifies neighbors.

        Vertical orientation:
          N/S pads sit above/below the pad assembly (same w × cp_h).
          E/W pads sit to the sides (cp_h × cp_w, rotated 90°).
        """
        if not self._neighbors:
            return

        cp_w = self.coupling_pad_width
        cp_h = self.coupling_pad_height
        cp_g = self.coupling_pad_gap

        # Outer edges of the two-pad assembly
        outer_y = h + g / 2  # top/bottom outer edge from centre
        outer_x = w / 2  # left/right outer edge from centre

        positions = [
            ("N", 0, outer_y + cp_g + cp_h / 2, cp_w, cp_h),
            ("S", 0, -(outer_y + cp_g + cp_h / 2), cp_w, cp_h),
            ("E", outer_x + cp_g + cp_h / 2, 0, cp_h, cp_w),
            ("W", -(outer_x + cp_g + cp_h / 2), 0, cp_h, cp_w),
        ]

        for direction, dx, dy, pad_w, pad_h in positions:
            if direction in self._neighbors or len(self._neighbors) > 0:
                pad = self._create_pad(x0 + dx, y0 + dy, pad_w, pad_h)
                self.add_geometry(pad, layer="base_metal")

    def _create_ground_cutout(self, x0, y0, w, h, g):
        """Create ground plane subtraction region (vertical orientation)."""
        margin = self.subtract_gap
        cp_h = self.coupling_pad_height
        cp_g = self.coupling_pad_gap

        outer_y = h + g / 2  # top/bottom outer edge
        outer_x = w / 2  # left/right outer edge

        has_ns = any(d in self._neighbors for d in ["N", "S"]) or len(self._neighbors) > 0
        has_ew = any(d in self._neighbors for d in ["E", "W"]) or len(self._neighbors) > 0

        if has_ns:
            outer_y = outer_y + cp_g + cp_h
        if has_ew:
            outer_x = outer_x + cp_g + cp_h

        total_w = 2 * (outer_x + margin)
        total_h = 2 * (outer_y + margin)

        return Polygon(
            [
                (x0 - total_w / 2, y0 - total_h / 2),
                (x0 + total_w / 2, y0 - total_h / 2),
                (x0 + total_w / 2, y0 + total_h / 2),
                (x0 - total_w / 2, y0 + total_h / 2),
            ]
        )

    def _create_ports(self, x0, y0, w, h, g):
        """
        Define connection ports (vertical orientation).

        Vertical layout:
          readout  — East side of top pad (common convention)
          control_N / control_S — above/below the pad assembly (drive lines)
          coupler_E / coupler_W — lateral coupling pads
        """
        cpw_w = self.cpw_width
        cpw_g = self.cpw_gap
        cpw_ext = self.cpw_extension
        cp_h = self.coupling_pad_height
        cp_g = self.coupling_pad_gap

        outer_y = h + g / 2
        outer_x = w / 2

        # Readout port — East side, at qubit centre height
        self.add_port(
            "readout", position=(x0 + outer_x + cpw_ext, y0), direction=0, width=cpw_w, gap=cpw_g
        )

        # Drive/control ports — top and bottom
        self.add_port(
            "control_N",
            position=(x0, y0 + outer_y + self.control_distance_E),
            direction=90,
            width=cpw_w,
            gap=cpw_g,
        )
        self.add_port(
            "control_S",
            position=(x0, y0 - outer_y - self.control_distance_W),
            direction=270,
            width=cpw_w,
            gap=cpw_g,
        )

        # Coupling ports (only if neighbors)
        if "N" in self._neighbors or len(self._neighbors) > 0:
            self.add_port(
                "coupler_N",
                position=(x0, y0 + outer_y + cp_g + cp_h + cpw_ext),
                direction=90,
                width=cpw_w,
                gap=cpw_g,
            )
        if "S" in self._neighbors or len(self._neighbors) > 0:
            self.add_port(
                "coupler_S",
                position=(x0, y0 - outer_y - cp_g - cp_h - cpw_ext),
                direction=270,
                width=cpw_w,
                gap=cpw_g,
            )
        if "E" in self._neighbors or len(self._neighbors) > 0:
            self.add_port(
                "coupler_E",
                position=(x0 + outer_x + cp_g + cp_h + cpw_ext, y0),
                direction=0,
                width=cpw_w,
                gap=cpw_g,
            )
        if "W" in self._neighbors or len(self._neighbors) > 0:
            self.add_port(
                "coupler_W",
                position=(x0 - outer_x - cp_g - cp_h - cpw_ext, y0),
                direction=180,
                width=cpw_w,
                gap=cpw_g,
            )

    def _create_refpoints(self, x0, y0, w, h, g):
        """Define reference points (vertical orientation)."""
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("junction", (x0, y0))
        self.add_refpoint("pad_bottom_center", (x0, y0 - h / 2 - g / 2))
        self.add_refpoint("pad_top_center", (x0, y0 + h / 2 + g / 2))
        self.add_refpoint("readout_connection", (x0 + w / 2 + g, y0))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return routing contact points in assembly coordinates (vertical orientation).

        Required keys:
            - "drive":   North side of top pad (microwave drive)
            - "flux":    Center (junction area)
            - "readout": East side of pad assembly (resonator coupling)

        Optional (based on neighbors):
            - "coupler_N", "coupler_S", "coupler_E", "coupler_W"
        """
        x0, y0 = self.pos_x, self.pos_y
        w, h, g = self.pad_width, self.pad_height, self.pad_gap
        cp_g, cp_h = self.coupling_pad_gap, self.coupling_pad_height

        outer_y = h + g / 2  # top/bottom outer edge
        outer_x = w / 2  # left/right outer edge

        points = {
            "drive": (x0, y0 + outer_y),
            "flux": (x0, y0),
            "readout": (x0 + outer_x, y0),
        }

        if "N" in self._neighbors or len(self._neighbors) > 0:
            points["coupler_N"] = (x0, y0 + outer_y + cp_g + cp_h)
        if "S" in self._neighbors or len(self._neighbors) > 0:
            points["coupler_S"] = (x0, y0 - outer_y - cp_g - cp_h)
        if "E" in self._neighbors or len(self._neighbors) > 0:
            points["coupler_E"] = (x0 + outer_x + cp_g + cp_h, y0)
        if "W" in self._neighbors or len(self._neighbors) > 0:
            points["coupler_W"] = (x0 - outer_x - cp_g - cp_h, y0)

        return points
