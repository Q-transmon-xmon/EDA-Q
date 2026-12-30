"""Coupling components constructed from allocated device terminals, in metres."""

import math

import klayout.db as kdb

from edaq.core.component_types import Coupler
from edaq.core.parameters import Param
from edaq.devices.library import ComponentModel
from edaq.elements.couplers.qf36_coupler import QF36Coupler
from edaq.pdk.qfoundry import DBU, box, to_shapely


def shifted(terminal, gap):
    angle = math.radians(terminal.direction)
    return (
        terminal.position[0] + gap * math.cos(angle),
        terminal.position[1] + gap * math.sin(angle),
    )


class FloatingBridge(Coupler):
    """One floating conductor with two capacitive ends and no flux capability."""

    ends = Param("List", "Resolved endpoints [x, y, outward direction]", default=[])
    trace_width = Param("Length", "Bridge conductor width", default="15um")
    margin = Param("Length", "Ground isolation margin", default="30um")

    def make(self):
        if len(self.ends) != 2:
            raise ValueError("A floating bridge requires two resolved ends")
        a, b = self.ends
        if math.dist(a[:2], b[:2]) < 100e-6:
            raise ValueError("Insufficient space for floating bridge end pads")
        # Each bridge approaches its two device pads along the terminal normal.
        # A diagonal centerline would intrude into the nominal capacitive gap.
        horizontal = abs(a[2] % 180) < 1e-6
        if horizontal:
            middle = (a[0] + b[0]) / 2
            points = [a[:2], (middle, a[1]), (middle, b[1]), b[:2]]
        else:
            middle = (a[1] + b[1]) / 2
            points = [a[:2], (a[0], middle), (b[0], middle), b[:2]]
        points = [p for i, p in enumerate(points) if i == 0 or tuple(p) != tuple(points[i - 1])]
        vertices = [kdb.DPoint(x * 1e6, y * 1e6) for x, y in points]
        core = kdb.Region(kdb.DPath(vertices, self.trace_width * 1e6).polygon().to_itype(DBU))
        for x, y, angle in self.ends:
            # Pads extend inward from the capacitive edge, preserving the requested gap.
            pad = box(-30, -50, 0, 50)
            pad.transform(kdb.ICplxTrans(1, angle, False, round(x / 1e-9), round(y / 1e-9)))
            core += pad
        self.metal = core.merged()
        self.envelope = to_shapely(self.metal.sized(round(self.margin / 1e-9)))
        self.add_geometry(to_shapely(self.metal), "base_metal")
        self.add_geometry(self.envelope, "base_metal", subtract=True)
        for tag, end in zip(("qubit_A", "qubit_B"), self.ends, strict=False):
            self.add_terminal(
                tag,
                tuple(end[:2]),
                end[2],
                node=self.name,
                role="coupling",
                interface="capacitive",
                capabilities=("coupling",),
                unused="required",
            )
        self.metadata = {"coupler_kind": "fixed", "junction_count": 0}

    def get_contact_points(self):
        return {name: t.position for name, t in self.terminals.items()}


class ResolvedSQUIDBridge(QF36Coupler):
    ends = Param("List", "Resolved endpoints [x, y, direction]", default=[])

    def arm_regions(self, upper, lower):
        # Preserve the evaporation orientation. Lower and upper arms may have
        # different lengths because the neighboring devices need not be identical.
        horizontal = abs(self.ends[0][2] % 180) < 1e-6
        nodes = ("A", "B") if horizontal else ("B", "A")
        self.end_nodes = nodes
        islands = {"A": upper, "B": lower}
        for (x, y, _), node in zip(self.ends, nodes, strict=False):
            ex, ey = (x - self.pos_x) * 1e6, (y - self.pos_y) * 1e6
            root = (
                0,
                (self.island_gap / 2 + self.island_height / 2) * 1e6 * (1 if node == "A" else -1),
            )
            if math.dist(root, (ex, ey)) < 60:
                raise ValueError("Insufficient space for resolved SQUID arm")
            # L-shaped access is allowed; the full layout validator checks clearance.
            pts = [root, (0, ey), (ex, ey)] if horizontal else [root, (ex, root[1]), (ex, ey)]
            pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
            arm = kdb.Region(kdb.DPath([kdb.DPoint(*p) for p in pts], 15).polygon().to_itype(DBU))
            angle = self.ends[0 if node == nodes[0] else 1][2]
            pad = box(-30, -40 if horizontal else -50, 0, 40 if horizontal else 50)
            pad.transform(kdb.ICplxTrans(1, angle, False, round(ex / DBU), round(ey / DBU)))
            islands[node] += arm + pad
        return islands["A"], islands["B"]

    def make(self):
        if len(self.ends) != 2:
            raise ValueError("A SQUID bridge requires two resolved ends")
        self.make_squid("resolved")
        for tag, end, node in zip(("qubit_A", "qubit_B"), self.ends, self.end_nodes, strict=False):
            self.add_terminal(
                tag,
                tuple(end[:2]),
                end[2],
                node=f"{self.name}.{node}",
                role="coupling",
                interface="capacitive",
                capabilities=("coupling",),
                unused="required",
            )
        self.terminal("flux", 65, 5, 270, "SQUID", "coupler_flux", "inductive_projection")
        self.metadata["coupler_kind"] = "tunable"


def bridge_factory(component_class, process_model):
    def build(design, edge, left, right, gap):
        design.pdk.technology.require_model(process_model)
        if abs((left.direction - right.direction) % 360 - 180) > 1e-6:
            raise ValueError(f"{edge.name}: bridge ports must face each other")
        # Canonical geometric order is independent of logical edge order.
        ordered = sorted((left, right), key=lambda t: t.position)
        if abs(ordered[0].position[0] - ordered[1].position[0]) < 1e-9:
            ordered = sorted((left, right), key=lambda t: t.position[1])
        ends = [(*shifted(t, gap), (t.direction + 180) % 360) for t in ordered]
        axis = math.radians(ordered[0].direction)
        delta = tuple(b - a for a, b in zip(ends[0][:2], ends[1][:2], strict=False))
        if delta[0] * math.cos(axis) + delta[1] * math.sin(axis) <= 0:
            raise ValueError(f"{edge.name}: capacitive gap consumes available bridge span")
        options = dict(edge.options)
        if set(options) & {"ends", "pos_x", "pos_y", "chip"}:
            raise ValueError("Coupler pose and ends belong to the connection resolver")
        item = ComponentModel(component_class, process_model).create(
            design,
            edge.name,
            chip="quantum",
            pos_x=sum(t.position[0] for t in ordered) / 2,
            pos_y=sum(t.position[1] for t in ordered) / 2,
            ends=ends,
            **options,
        )
        for tag, target in zip(("qubit_A", "qubit_B"), ordered, strict=False):
            design.add_capacitive_link(
                edge.name + "_" + tag, (item.name, tag), (target.component, target.name), gap=gap
            )
        return item

    return build
