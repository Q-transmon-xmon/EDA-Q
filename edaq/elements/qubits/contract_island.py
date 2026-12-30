"""A test-only capacitor adapter used to exercise a PDK without Josephson devices."""

from edaq.core.component_types import Qubit
from edaq.core.parameters import Param
from edaq.pdk.qfoundry import move, to_shapely


class ContractIsland(Qubit):
    island_width = Param("Length", "Capacitor width", default="500um")
    island_height = Param("Length", "Capacitor height", default="220um")
    island_gap = Param("Length", "Island gap", default="50um")

    def make(self):
        pads = self.design.pdk.capacitor_islands(
            self.island_width * 1e6, self.island_height * 1e6, self.island_gap * 1e6
        )
        self.islands = tuple(to_shapely(move(p, self.pos_x * 1e6, self.pos_y * 1e6)) for p in pads)
        for island in self.islands:
            self.add_geometry(island, "base_metal")
        from shapely.ops import unary_union

        self.envelope = unary_union(self.islands).convex_hull.buffer(30e-6, join_style=2)
        self.add_geometry(self.envelope, "base_metal", subtract=True)
        w, h, g = self.island_width, self.island_height, self.island_gap
        for name, x, y, direction, node in (
            ("east", w / 2, 90e-6, 0, "A"),
            ("west", -w / 2, -90e-6, 180, "B"),
            ("north", 0, h + g / 2, 90, "A"),
            ("south", 0, -h - g / 2, 270, "B"),
        ):
            self.add_terminal(
                name,
                (self.pos_x + x, self.pos_y + y),
                direction,
                node=f"{self.name}.{node}",
                role="coupling",
                interface="capacitive",
                capabilities=("coupling",),
                unused="sealed",
            )
        for name, dx, dy, direction, role in (
            ("microwave", -150e-6, -160e-6, 270, "drive"),
            ("sense", -150e-6, 180e-6, 180, "resonator"),
        ):
            self.add_terminal(
                name,
                (self.pos_x + dx, self.pos_y + dy),
                direction,
                role=role,
                interface="capacitive_projection",
                capabilities=(role,),
            )
        self.metadata = {"test_only": True, "junction_count": 0}

    def get_contact_points(self):
        return {name: t.position for name, t in self.terminals.items()}
