"""
Fluxonium qubit component - tunable qubit design.

The fluxonium is a flux-tunable qubit with a large shunting inductance,
offering improved coherence times.
"""

from shapely.geometry import Polygon
from shapely.ops import unary_union

from edaq.core.component_types import Qubit
from edaq.core.parameters import Param


class Fluxonium(Qubit):
    """
    Fluxonium qubit with large inductance shunt.

    Features a Josephson junction in series with a large inductance
    (implemented as a meandered wire), providing flux tunability
    and improved coherence.

    Geometry Layers:
        - base_metal: Capacitor pads and inductor
        - junction: Josephson junction

    Ports:
        - flux_line: Connection for flux control
        - readout: Connection for readout

    Example:
        >>> design = Design()
        >>> flux = design.add_component(
        ...     Fluxonium,
        ...     'F1',
        ...     pad_width='500um',
        ...     inductor_length='2mm',
        ...     jj_width='150nm'
        ... )
    """

    # Capacitor pads
    pad_width = Param("Length", "Width of capacitor pads", default="500um")
    pad_height = Param("Length", "Height of capacitor pads", default="300um")
    pad_gap = Param("Length", "Gap between pads", default="40um")

    # Josephson junction
    jj_width = Param("Length", "JJ width", default="150nm")
    jj_length = Param("Length", "JJ finger length", default="5um")

    # Shunting inductor
    inductor_width = Param("Length", "Inductor trace width", default="2um")
    inductor_length = Param("Length", "Total inductor length", default="2mm")
    meander_pitch = Param("Length", "Inductor meander pitch", default="20um")

    # CPW parameters
    cpw_width = Param("Length", "CPW width", default="10um")
    cpw_gap = Param("Length", "CPW gap", default="6um")

    def make(self) -> None:
        """Generate fluxonium geometry."""
        x0, y0 = self.pos_x, self.pos_y
        w = self.pad_width
        h = self.pad_height
        g = self.pad_gap

        # Create capacitor pads
        left_pad = self._create_pad(x0 - w / 2 - g / 2, y0, w, h)
        right_pad = self._create_pad(x0 + w / 2 + g / 2, y0, w, h)

        self.add_geometry(left_pad, layer="base_metal")
        self.add_geometry(right_pad, layer="base_metal")

        # Create Josephson junction
        junction = self._create_junction(x0, y0)
        self.add_geometry(junction, layer="junction")

        # Create shunting inductor (meandered wire)
        inductor = self._create_inductor(x0, y0 - h / 2)
        self.add_geometry(inductor, layer="base_metal")

        # Ground cutout
        cutout = self._create_ground_cutout(x0, y0, w, h, g)
        self.add_geometry(cutout, layer="base_metal", subtract=True)

        # Ports
        self._create_ports(x0, y0, w, h, g)

        # Reference points
        self.add_refpoint("origin", (x0, y0))
        self.add_refpoint("junction", (x0, y0))

    def _create_pad(self, x: float, y: float, w: float, h: float) -> Polygon:
        """Create rectangular pad."""
        return Polygon(
            [
                (x - w / 2, y - h / 2),
                (x + w / 2, y - h / 2),
                (x + w / 2, y + h / 2),
                (x - w / 2, y + h / 2),
            ]
        )

    def _create_junction(self, x0: float, y0: float) -> Polygon:
        """Create Josephson junction."""
        jj_w = self.jj_width
        jj_l = self.jj_length

        return Polygon(
            [
                (x0 - jj_w / 2, y0 - jj_l / 2),
                (x0 + jj_w / 2, y0 - jj_l / 2),
                (x0 + jj_w / 2, y0 + jj_l / 2),
                (x0 - jj_w / 2, y0 + jj_l / 2),
            ]
        )

    def _create_inductor(self, x_start: float, y_start: float) -> Polygon:
        """Create meandered inductor."""
        ind_w = self.inductor_width
        ind_l = self.inductor_length
        pitch = self.meander_pitch

        # Simple meandered path
        segments = []
        x, y = x_start, y_start
        direction = 1
        remaining_length = ind_l

        while remaining_length > 0:
            segment_length = min(pitch, remaining_length)

            # Horizontal segment
            seg = Polygon(
                [
                    (x, y - ind_w / 2),
                    (x + direction * segment_length, y - ind_w / 2),
                    (x + direction * segment_length, y + ind_w / 2),
                    (x, y + ind_w / 2),
                ]
            )
            segments.append(seg)

            x += direction * segment_length
            remaining_length -= segment_length

            if remaining_length > 0:
                # Vertical segment
                y -= pitch
                seg = Polygon(
                    [
                        (x - ind_w / 2, y),
                        (x + ind_w / 2, y),
                        (x + ind_w / 2, y + pitch),
                        (x - ind_w / 2, y + pitch),
                    ]
                )
                segments.append(seg)
                remaining_length -= pitch
                direction *= -1

        return unary_union(segments) if segments else segments[0]

    def _create_ground_cutout(self, x0: float, y0: float, w: float, h: float, g: float) -> Polygon:
        """Create ground plane cutout."""
        margin = 30e-6
        total_w = w + g + 2 * margin
        total_h = h + self.inductor_length / 2 + 2 * margin

        return Polygon(
            [
                (x0 - total_w / 2, y0 - total_h),
                (x0 + total_w / 2, y0 - total_h),
                (x0 + total_w / 2, y0 + h / 2 + margin),
                (x0 - total_w / 2, y0 + h / 2 + margin),
            ]
        )

    def _create_ports(self, x0: float, y0: float, w: float, h: float, g: float) -> None:
        """Define ports."""
        cpw_w = self.cpw_width
        cpw_g = self.cpw_gap

        # Flux control line
        self.add_port(
            "flux_line",
            position=(x0, y0 - h / 2 - self.inductor_length / 2),
            direction=270,
            width=cpw_w,
            gap=cpw_g,
        )

        # Readout port
        self.add_port("readout", position=(x0, y0 + h / 2), direction=90, width=cpw_w, gap=cpw_g)

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Return qubit contact points for drive, flux, and readout."""
        x0, y0 = self.pos_x, self.pos_y
        h = self.pad_height
        ind_l = self.inductor_length
        return {
            "drive": (x0, y0 + h / 2),
            "flux": (x0, y0 - h / 2 - ind_l / 2),
            "readout": (x0, y0 + h / 2),
        }
