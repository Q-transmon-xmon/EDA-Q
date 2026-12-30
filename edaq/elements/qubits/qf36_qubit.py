"""The current QFoundry 36-qubit design's original PDK two-island SQUID."""

from edaq.core.component_types import Qubit
from edaq.core.parameters import Param
from edaq.elements.qf36_squid import QF36SquidGeometry


class QF36Qubit(QF36SquidGeometry, Qubit):
    island_width = Param("Length", "PDK capacitor island width", default="420um")
    island_height = Param("Length", "PDK capacitor island height", default="200um")
    island_gap = Param("Length", "Island separation", default="40um")
    squid_spacing = Param("Length", "Two junction center spacing", default="40um")
    jj_width = Param("Length", "Manhattan junction finger width", default="250nm")
    cutout_margin = Param("Length", "Isolation envelope dilation", default="30um")
    pdk_path = Param("String", "Supplied QFoundry PDK directory", default="")

    def make(self):
        self.make_squid()
        w, h, g = self.island_width * 1e6, self.island_height * 1e6, self.island_gap * 1e6
        self.terminal("island_A", 0, h / 2 + g / 2, 90, "A", "island")
        self.terminal("island_B", 0, -h / 2 - g / 2, 270, "B", "island")
        # Horizontal arms contact different islands at y=+70/-70.
        self.terminal("coupler_E", w / 2, 70, 0, "A", "capacitive")
        self.terminal("coupler_W", -w / 2, -70, 180, "B", "capacitive")
        self.terminal("coupler_N", 0, h + g / 2, 90, "A", "capacitive")
        self.terminal("coupler_S", 0, -h - g / 2, 270, "B", "capacitive")
        # Projection targets belong to the quantum die, not the carrier net.
        self.terminal("drive", -130, -140, 270, "B", "drive", "capacitive_projection")
        self.terminal("flux", 65, 5, 270, "SQUID", "qubit_flux", "inductive_projection")
        self.terminal("readout", -130, 160, 180, "A", "resonator", "capacitive_projection")
