"""Independent floating SQUID coupler with two PDK islands and two junctions."""

from edaq.core.component_types import Coupler
from edaq.core.parameters import Param
from edaq.elements.qf36_squid import QF36SquidGeometry


class QF36Coupler(QF36SquidGeometry, Coupler):
    island_width = Param("Length", "PDK capacitor island width", default="280um")
    island_height = Param("Length", "PDK capacitor island height", default="100um")
    island_gap = Param("Length", "Island separation", default="40um")
    squid_spacing = Param("Length", "Two junction center spacing", default="40um")
    jj_width = Param("Length", "Manhattan junction finger width", default="300nm")
    cutout_margin = Param("Length", "Isolation envelope dilation", default="30um")
    pdk_path = Param("String", "Supplied QFoundry PDK directory", default="")
    pitch = Param("Length", "Neighboring qubit center spacing", default="3000um")
    capacitive_gap = Param("Length", "Arm-to-qubit separation", default="12um")
    orientation = Param(
        "String", "Arm direction", default="horizontal", choices=["horizontal", "vertical"]
    )

    def make(self):
        self.make_squid(self.orientation)
        if self.orientation == "horizontal":
            end = self.pitch * 1e6 / 2 - 210 - self.capacitive_gap * 1e6
            self.terminal("qubit_A", -end, 70, 180, "A", "capacitive")
            self.terminal("qubit_B", end, -70, 0, "B", "capacitive")
        else:
            end = self.pitch * 1e6 / 2 - 220 - self.capacitive_gap * 1e6
            # Lower arm is island B; upper arm is island A.
            self.terminal("qubit_A", 0, -end, 270, "B", "capacitive")
            self.terminal("qubit_B", 0, end, 90, "A", "capacitive")
        self.terminal("island_A", 0, 70, 90, "A", "island")
        self.terminal("island_B", 0, -70, 270, "B", "island")
        self.terminal("flux", 65, 5, 270, "SQUID", "coupler_flux", "inductive_projection")
