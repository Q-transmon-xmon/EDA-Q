"""The archived scpd QF36 v1 SQUID qubit, with its original island construction."""

from edaq.elements.qubits.qf36_qubit import QF36Qubit
from edaq.pdk.qfoundry import box


class FixedCouplingQubit(QF36Qubit):
    def capacitor_regions(self, w, h, g):
        return tuple(
            r.round_corners(10000, 10000, 64)
            for r in (
                box(-w / 2, g / 2, w / 2, g / 2 + h),
                box(-w / 2, -g / 2 - h, w / 2, -g / 2),
            )
        )

    def isolation_region(self, w, h, g):
        # Original v1 has a 40 um lateral and vertical guard and 40 um corner radius.
        return box(-w / 2 - 40, -g / 2 - h - 40, w / 2 + 40, g / 2 + h + 40).round_corners(
            40000, 40000, 64
        )

    def make(self):
        self.make_squid()
        w, h, g = self.island_width * 1e6, self.island_height * 1e6, self.island_gap * 1e6
        self.terminal("coupler_E", w / 2, g / 2 + h / 2, 0, "A", "capacitive")
        self.terminal("coupler_W", -w / 2, g / 2 + h / 2, 180, "A", "capacitive")
        self.terminal("coupler_N", 0, h + g / 2, 90, "A", "capacitive")
        self.terminal("coupler_S", 0, -h - g / 2, 270, "B", "capacitive")
        self.terminal("drive", -150, -140, 270, "B", "drive", "capacitive_projection")
        self.terminal("flux", 0, 5, 270, "SQUID", "qubit_flux", "inductive_projection")
        self.terminal("readout", 120, 120, 180, "A", "resonator", "capacitive_projection")
