"""
Purcell filter for protecting readout resonators.

Prevents qubit relaxation through the readout chain.
"""

from shapely.geometry import LineString

from edaq.core.component import Component
from edaq.core.parameters import Param


class PurcellFilter(Component):
    """
    Purcell filter to protect qubit from readout line.

    A bandstop filter placed between the readout resonator and
    feedline to suppress Purcell decay.

    Geometry Layers:
        - base_metal: Filter structure
        - base_metal (subtract=True): Ground gaps

    Ports:
        - input: From readout resonator
        - output: To feedline

    Example:
        >>> design = Design()
        >>> filter = design.add_component(
        ...     PurcellFilter,
        ...     'PF1',
        ...     center_freq='7.5GHz',
        ...     bandwidth='100MHz'
        ... )
    """

    # Filter parameters
    center_freq = Param("Frequency", "Center frequency", default="7.5GHz")
    bandwidth = Param("Frequency", "Filter bandwidth", default="100MHz")

    # CPW parameters
    cpw_width = Param("Length", "CPW center width", default="10um")
    cpw_gap = Param("Length", "CPW gap", default="6um")

    # Resonator stub
    stub_length = Param("Length", "Stub resonator length", default="3mm")
    stub_width = Param("Length", "Stub width", default="20um")
    stub_gap = Param("Length", "Coupling gap", default="10um")

    def make(self) -> None:
        """Generate Purcell filter geometry."""
        x0, y0 = self.pos_x, self.pos_y
        cpw_w = self.cpw_width
        stub_l = self.stub_length
        stub_w = self.stub_width

        # Main CPW line
        cpw_line = LineString([(x0 - 500e-6, y0), (x0 + 500e-6, y0)])
        cpw_trace = cpw_line.buffer(cpw_w / 2, cap_style=2)
        self.add_geometry(cpw_trace, layer="base_metal")

        # Stub resonator (perpendicular)
        stub_line = LineString([(x0, y0), (x0, y0 + stub_l)])
        stub_trace = stub_line.buffer(stub_w / 2, cap_style=1)
        self.add_geometry(stub_trace, layer="base_metal")

        # Ground gaps
        gap_w = self.cpw_gap
        ground_gap = cpw_line.buffer(cpw_w / 2 + gap_w, cap_style=2)
        self.add_geometry(ground_gap, layer="base_metal", subtract=True)

        stub_gap = stub_line.buffer(stub_w / 2 + gap_w, cap_style=1)
        self.add_geometry(stub_gap, layer="base_metal", subtract=True)

        # Ports
        self.add_port("input", position=(x0 - 500e-6, y0), direction=180, width=cpw_w, gap=gap_w)

        self.add_port("output", position=(x0 + 500e-6, y0), direction=0, width=cpw_w, gap=gap_w)

        self.add_refpoint("origin", (x0, y0))

    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """Return filter input/output contact points."""
        x0, y0 = self.pos_x, self.pos_y
        return {
            "input": (x0 - 500e-6, y0),
            "output": (x0 + 500e-6, y0),
        }
