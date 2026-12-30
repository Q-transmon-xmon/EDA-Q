"""One complete carrier conductor, including launchers and end termination."""

import math

import klayout.db as kdb

from edaq.core.component_types import TransmissionLine
from edaq.core.parameters import Param
from edaq.elements.qf36_geometry import cpw_regions, launcher
from edaq.pdk.qfoundry import box, to_shapely


class QF36Route(TransmissionLine):
    points = Param("List", "Unrounded centerline in metres", default=[[0, 0], [0.001, 0]])
    role = Param("String", "Signal function", default="drive")
    target = Param("String", "Field-coupled target", default="")
    width = Param("Length", "CPW core width", default="15.5um")
    gap = Param("Length", "CPW slot width", default="7um")
    radius = Param("Length", "Fixed bend radius", default="50um")
    package_ports = Param("List", "Package pad centers in metres", default=[])
    package_directions = Param(
        "List", "Inward package normals in degrees; empty uses legacy x sides", default=[]
    )
    launcher_style = Param(
        "String", "Package geometry", default="tapered", choices=["tapered", "v1"]
    )
    target_terminal = Param("String", "Resolved target terminal name", default="")

    def make(self):
        flux = self.role in {"qubit_flux", "coupler_flux"}
        core, envelope, self.centerline_points = cpw_regions(
            self.points, self.width, self.gap, self.radius, grounded_end=flux
        )
        for index, (x, y) in enumerate(self.package_ports):
            direction = (
                self.package_directions[index] if self.package_directions else 180 if x > 0 else 0
            )
            if self.launcher_style == "v1":
                metal = box(x * 1e6 - 150, y * 1e6 - 60, x * 1e6 + 150, y * 1e6 + 60)
                outer = metal.sized(40000)
            else:
                if self.package_directions:
                    metal, outer = launcher(1000, 0, self.width * 1e6, self.gap * 1e6)
                    transform = kdb.ICplxTrans(
                        1, direction - 180, False, round(x / 1e-9), round(y / 1e-9)
                    )
                    metal = metal.moved(-1000000, 0).transformed(transform)
                    outer = outer.moved(-1000000, 0).transformed(transform)
                else:
                    metal, outer = launcher(x * 1e6, y * 1e6, self.width * 1e6, self.gap * 1e6)
            core += metal
            envelope += outer
            self.add_terminal(
                f"package_{index}",
                (x, y),
                direction,
                node=self.name,
                role="package",
                chip=self.chip,
                interface="package",
            )
        if flux and self.launcher_style != "v1":
            x, y = (v * 1e6 for v in self.points[-1])
            half = self.width * 1e6 / 2
            core += box(x - half, y - 1, x + half, y + 6)
        elif self.role in {"drive", "resonator"}:
            x, y = (v * 1e6 for v in self.points[0 if self.role == "resonator" else -1])
            pad = box(x - 25, y - 25, x + 25, y + 25)
            core += pad
            envelope += pad.sized(round(self.gap / 1e-9))
        self.add_geometry(to_shapely(core.merged()), "base_metal")
        self.add_geometry(to_shapely(envelope.merged()), "base_metal", subtract=True)
        for name, index, a, b in [("start", 0, 0, 1), ("end", -1, -2, -1)]:
            p, q = self.centerline_points[a], self.centerline_points[b]
            angle = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
            if name == "start":
                angle = (angle + 180) % 360
            self.add_terminal(
                name,
                self.centerline_points[index],
                angle,
                node="GND" if flux else self.name,
                role="route",
                chip=self.chip,
            )
        self.metadata = {"role": self.role, "grounded_end": flux}

    def get_contact_points(self):
        return {name: terminal.position for name, terminal in self.terminals.items()}

    def get_length(self):
        return sum(
            math.dist(a, b)
            for a, b in zip(self.centerline_points, self.centerline_points[1:], strict=False)
        )
