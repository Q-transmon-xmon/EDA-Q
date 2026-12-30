"""
Tunable coupler with capacitive coupling arms.

Geometry derived from scpd QF36 tqtc/devices.py.  Each coupler is a
floating two-island SQUID oscillator with narrow metal arms that reach
toward the neighbouring qubit islands, providing capacitive coupling
without a physical CPW connection.

scpd reference (all dimensions in µm, relative to coupler centre):

  Horizontal coupler  (pitch = 1450 µm, end = pitch/2 - 222 = 503 µm):
    upper island  +  left arm:
        trace  box(-end, 62.5, -120, 77.5)       # 15 µm wide, reaching left
        T-pad  box(-end, 30, -end+30, 110)        # 30×80 µm end pad
    lower island  +  right arm:
        trace  box(120, -77.5, end, -62.5)
        T-pad  box(end-30, -110, end, -30)

  Vertical coupler  (end = pitch/2 - 232 = 493 µm):
    upper island  +  top arm:
        trace  box(-7.5, 100, 7.5, end)           # 15 µm wide, reaching up
        T-pad  box(-50, end-30, 50, end)          # 100×30 µm end pad
    lower island  +  bottom arm:
        trace  box(-7.5, -end, 7.5, -100)
        T-pad  box(-50, -end, 50, -end+30)
"""

from __future__ import annotations

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from edaq.core.component_types import Coupler
from edaq.core.parameters import Param


class TunableCoupler(Coupler):
    """
    Two-island tunable coupler with capacitive arm extensions.

    The coupler has two floating base-metal islands separated by a SQUID
    (two Josephson junctions).  Each island carries one coupling arm that
    reaches toward a neighbouring qubit.  The arm ends in a T-shaped pad
    that sits close to (but does not touch) the qubit island.

    Orientation:
        "horizontal" — arms extend along ±X; left arm from upper island,
                        right arm from lower island (matching scpd convention)
        "vertical"   — arms extend along ±Y; top arm from upper island,
                        bottom arm from lower island

    Parameters
    ----------
    island_width  : Width of each capacitor island (default 280 µm)
    island_height : Height of each capacitor island (default 100 µm)
    island_gap    : Vertical gap between the two islands (default 40 µm)
    corner_radius : Island corner rounding radius (default 10 µm)
    arm_trace_width : Width of the coupling arm trace (default 15 µm)
    arm_tpad_size : Size of the T-pad at the arm tip (default 30 µm)
    arm_end       : Distance from coupler centre to arm T-pad outer edge,
                    computed automatically from pitch if left at 0.
    pitch         : Qubit-to-qubit pitch, used to compute arm_end when
                    arm_end == 0.  Default 1450 µm matches QF36.
    arm_inset_h   : x-offset from island edge to arm root, horizontal mode
                    (default 120 µm, from scpd geometry)
    arm_inset_v   : y-offset from island edge to arm root, vertical mode
                    (default 100 µm)
    squid_spacing : Lateral separation of the two SQUID junctions
                    (default 40 µm, matching QF36)
    jj_width      : Junction width (default 300 nm, scpd coupler value)
    subtract_gap  : Ground plane cutout margin (default 30 µm)
    """

    # Island geometry
    island_width = Param("Length", "Width of each capacitor island", default="280um")
    island_height = Param("Length", "Height of each capacitor island", default="100um")
    island_gap = Param("Length", "Vertical gap between islands", default="40um")
    corner_radius = Param("Length", "Island corner rounding radius", default="10um")

    # Coupling arm
    arm_trace_width = Param("Length", "Coupling arm trace width", default="15um")
    arm_tpad_size = Param("Length", "T-pad size at arm tip", default="30um")
    arm_end = Param("Length", "Arm tip distance from centre (0=auto)", default="0um")
    pitch = Param("Length", "Qubit pitch for auto arm_end", default="1450um")
    arm_inset_h = Param("Length", "Horizontal arm root x-inset from island edge", default="120um")
    arm_inset_v = Param("Length", "Vertical arm root y-inset from island edge", default="100um")

    # SQUID
    squid_spacing = Param("Length", "SQUID junction separation", default="40um")
    jj_width = Param("Length", "Junction width", default="300nm")
    jj_finger_w = Param("Length", "Junction finger width", default="3um")
    jj_finger_gap = Param("Length", "Junction finger gap", default="2um")
    jj_length = Param("Length", "Junction finger length", default="100nm")

    # Ground cutout
    subtract_gap = Param("Length", "Ground plane cutout margin", default="30um")

    def __init__(self, design, id, name, **options):
        self._orientation = options.pop("orientation", "horizontal")
        super().__init__(design, id, name, **options)

    # ------------------------------------------------------------------ make

    def make(self) -> None:
        w = self.island_width
        h = self.island_height
        g = self.island_gap
        x0 = self.pos_x
        y0 = self.pos_y

        # ── Two islands (vertical stack, same as Transmon) ──────────────
        upper_island = self._rounded_box(x0, y0 + g / 2 + h / 2, w, h)
        lower_island = self._rounded_box(x0, y0 - g / 2 - h / 2, w, h)
        self.add_geometry(upper_island, layer="base_metal")
        self.add_geometry(lower_island, layer="base_metal")

        # ── SQUID (two junctions) ───────────────────────────────────────
        jj_geom = self._create_squid(x0, y0, g)
        self.add_geometry(jj_geom, layer="junction")

        # ── Coupling arms ───────────────────────────────────────────────
        arm_end = self._get_arm_end()
        upper_arm, lower_arm = self._create_arms(x0, y0, w, h, g, arm_end)
        if upper_arm is not None:
            self.add_geometry(upper_arm, layer="base_metal")
        if lower_arm is not None:
            self.add_geometry(lower_arm, layer="base_metal")

        # ── Ground cutout ───────────────────────────────────────────────
        cutout = self._create_cutout(x0, y0, w, h, g, arm_end)
        self.add_geometry(cutout, layer="base_metal", subtract=True)

        # ── Ports / refpoints ───────────────────────────────────────────
        self._create_ports(x0, y0, w, h, g, arm_end)
        self.add_refpoint("origin", (x0, y0))

    # ---------------------------------------------------------------- helpers

    def _get_arm_end(self) -> float:
        """Distance from coupler centre to arm tip outer edge (metres)."""
        ae = self.arm_end
        if ae > 0:
            return float(ae)
        p = self.pitch
        if self._orientation == "horizontal":
            return float(p / 2 - 222e-6)
        else:
            return float(p / 2 - 232e-6)

    def _rounded_box(self, cx: float, cy: float, width: float, height: float) -> Polygon:
        """Rectangle with rounded corners (same algorithm as Transmon)."""
        r = min(self.corner_radius, width / 2, height / 2)
        if r <= 0:
            return Polygon(
                [
                    (cx - width / 2, cy - height / 2),
                    (cx + width / 2, cy - height / 2),
                    (cx + width / 2, cy + height / 2),
                    (cx - width / 2, cy + height / 2),
                ]
            )
        pts = []
        corners = [
            (cx + width / 2 - r, cy + height / 2 - r, 0),
            (cx - width / 2 + r, cy + height / 2 - r, 90),
            (cx - width / 2 + r, cy - height / 2 + r, 180),
            (cx + width / 2 - r, cy - height / 2 + r, 270),
        ]
        for ccx, ccy, start_deg in corners:
            for i in range(9):
                angle = np.radians(start_deg + i * 90 / 8)
                pts.append((ccx + r * np.cos(angle), ccy + r * np.sin(angle)))
        return Polygon(pts)

    def _rect(self, x1, y1, x2, y2):
        return Polygon([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])

    def _single_junction(self, x0, y0, pad_gap):
        fw = self.jj_finger_w
        fg = self.jj_finger_gap
        fl = self.jj_length
        te = y0 + pad_gap / 2
        be = y0 - pad_gap / 2
        bot = self._rect(x0 - fl / 2, be - fw, x0 + fl / 2, y0 - fg / 2)
        top = self._rect(x0 - fl / 2, y0 + fg / 2, x0 + fl / 2, te + fw)
        return unary_union([bot, top])

    def _create_squid(self, x0, y0, pad_gap):
        sp = self.squid_spacing
        offsets = [-sp / 2, sp / 2] if sp > 0 else [0.0]
        return unary_union([self._single_junction(x0 + dx, y0, pad_gap) for dx in offsets])

    def _create_arms(self, x0, y0, w, h, g, arm_end):
        """
        Return (upper_arm_polygon, lower_arm_polygon) for the chosen orientation.

        Horizontal (scpd convention):
          upper island → left arm  (arm_end to the left)
          lower island → right arm (arm_end to the right)
        Vertical:
          upper island → top arm
          lower island → bottom arm
        """
        tw = self.arm_trace_width
        ts = self.arm_tpad_size
        inh = self.arm_inset_h  # x-distance from coupler centre to arm root
        inv = self.arm_inset_v  # y-distance from island top to arm root

        if self._orientation == "horizontal":
            # Arm root y positions (centred on trace, offset from island centre)
            upper_y_centre = y0 + g / 2 + h / 2 - h / 4  # upper-island centroid
            lower_y_centre = y0 - g / 2 - h / 2 + h / 4

            # scpd: upper arm goes left (neg x), lower arm goes right (pos x)
            # trace occupies tw = 15 µm height band around the arm y-centre
            half_t = tw / 2

            # Upper (left) arm
            upper_trace = self._rect(
                x0 - arm_end, upper_y_centre - half_t, x0 - inh, upper_y_centre + half_t
            )
            upper_tpad = self._rect(
                x0 - arm_end, upper_y_centre - ts * 2, x0 - arm_end + ts, upper_y_centre + ts * 2
            )
            upper_arm = unary_union([upper_trace, upper_tpad])

            # Lower (right) arm
            lower_trace = self._rect(
                x0 + inh, lower_y_centre - half_t, x0 + arm_end, lower_y_centre + half_t
            )
            lower_tpad = self._rect(
                x0 + arm_end - ts, lower_y_centre - ts * 2, x0 + arm_end, lower_y_centre + ts * 2
            )
            lower_arm = unary_union([lower_trace, lower_tpad])

        else:  # vertical
            upper_x_centre = x0
            lower_x_centre = x0
            half_t = tw / 2

            # Upper (top) arm
            upper_trace = self._rect(
                upper_x_centre - half_t, y0 + inv, upper_x_centre + half_t, y0 + arm_end
            )
            upper_tpad = self._rect(x0 - ts * 2, y0 + arm_end - ts, x0 + ts * 2, y0 + arm_end)
            upper_arm = unary_union([upper_trace, upper_tpad])

            # Lower (bottom) arm
            lower_trace = self._rect(
                lower_x_centre - half_t, y0 - arm_end, lower_x_centre + half_t, y0 - inv
            )
            lower_tpad = self._rect(x0 - ts * 2, y0 - arm_end, x0 + ts * 2, y0 - arm_end + ts)
            lower_arm = unary_union([lower_trace, lower_tpad])

        return upper_arm, lower_arm

    def _create_cutout(self, x0, y0, w, h, g, arm_end):
        """Rectangular ground cutout that encloses islands and arms."""
        margin = self.subtract_gap
        ts = self.arm_tpad_size

        if self._orientation == "horizontal":
            # Arms extend along x; T-pad height is 4*ts centred on arm
            extent_x = arm_end + margin
            extent_y = g / 2 + h + ts * 2 + margin
        else:
            extent_x = w / 2 + ts * 2 + margin
            extent_y = arm_end + margin

        return self._rect(x0 - extent_x, y0 - extent_y, x0 + extent_x, y0 + extent_y)

    def _create_ports(self, x0, y0, w, h, g, arm_end):
        """Flux port at centre; coupling contact points at arm tips."""
        self.add_port("flux", position=(x0, y0), direction=0)
        if self._orientation == "horizontal":
            upper_y = y0 + g / 2 + h / 2 - h / 4
            lower_y = y0 - g / 2 - h / 2 + h / 4
            self.add_port("qubit_A", position=(x0 - arm_end, upper_y), direction=180)
            self.add_port("qubit_B", position=(x0 + arm_end, lower_y), direction=0)
        else:
            self.add_port("qubit_A", position=(x0, y0 + arm_end), direction=90)
            self.add_port("qubit_B", position=(x0, y0 - arm_end), direction=270)

    # ------------------------------------------------------ interface

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return coupler contact points.

        Keys:
            qubit_A : T-pad tip facing first neighbour
            qubit_B : T-pad tip facing second neighbour
            flux    : SQUID flux bias point (centre)
        """
        x0, y0 = self.pos_x, self.pos_y
        arm_end = self._get_arm_end()
        h, g = self.island_height, self.island_gap

        if self._orientation == "horizontal":
            upper_y = y0 + g / 2 + h / 2 - h / 4
            lower_y = y0 - g / 2 - h / 2 + h / 4
            return {
                "qubit_A": (x0 - arm_end, upper_y),
                "qubit_B": (x0 + arm_end, lower_y),
                "flux": (x0, y0),
            }
        else:
            return {
                "qubit_A": (x0, y0 + arm_end),
                "qubit_B": (x0, y0 - arm_end),
                "flux": (x0, y0),
            }
