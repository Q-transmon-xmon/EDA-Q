# Device composition adapted from scpd/designs/qf36/tqtc (MIT, TUM/MQSC 2026).
"""Shared PDK SQUID composition for native EDA-Q qubits and couplers."""

from typing import Any, Protocol

import klayout.db as kdb

from edaq.pdk.qfoundry import box, capacitor_islands, junction_template, move, to_shapely


class _QF36Owner(Protocol):
    rotation: float
    pos_x: float
    pos_y: float
    island_width: float
    island_height: float
    island_gap: float
    pitch: float
    capacitive_gap: float
    cutout_margin: float
    jj_width: float
    pdk_path: str
    squid_spacing: float
    design: Any
    name: str
    chip: str
    terminals: dict
    junctions: list[dict[str, Any]]
    islands: tuple[Any, ...]
    envelope: Any

    def capacitor_regions(self, width: float, height: float, gap: float) -> Any: ...
    def arm_regions(self, upper: Any, lower: Any) -> tuple[Any, Any]: ...
    def isolation_region(self, width: float, height: float, gap: float) -> Any: ...
    def add_geometry(self, *args: Any, **kwargs: Any) -> None: ...
    def add_refpoint(self, *args: Any, **kwargs: Any) -> None: ...
    def add_terminal(self, *args: Any, **kwargs: Any) -> Any: ...


class QF36SquidGeometry:
    def make_squid(self: _QF36Owner, orientation: str = ""):
        if abs(self.rotation) > 1e-9:
            raise ValueError(
                "QF36 SQUIDs retain the PDK evaporation orientation; rotation must be zero"
            )
        x, y = self.pos_x * 1e6, self.pos_y * 1e6
        w, h, g = self.island_width * 1e6, self.island_height * 1e6, self.island_gap * 1e6
        provider = self.design.pdk
        pads = (
            self.capacitor_regions(w, h, g)
            if hasattr(type(self), "capacitor_regions")
            else (
                provider.capacitor_islands(w, h, g)
                if provider
                else capacitor_islands(w, h, g, self.pdk_path)
            )
        )
        upper, lower = (r.dup() for r in pads)
        if orientation == "horizontal":
            end = self.pitch * 1e6 / 2 - 210 - self.capacitive_gap * 1e6
            upper += box(-end, 62.5, -120, 77.5) + box(-end, 30, -end + 30, 110)
            lower += box(120, -77.5, end, -62.5) + box(end - 30, -110, end, -30)
        elif orientation == "vertical":
            end = self.pitch * 1e6 / 2 - 220 - self.capacitive_gap * 1e6
            upper += box(-7.5, 100, 7.5, end) + box(-50, end - 30, 50, end)
            lower += box(-7.5, -end, 7.5, -100) + box(-50, -end, 50, -end + 30)
        elif orientation == "resolved":
            upper, lower = self.arm_regions(upper, lower)
        raw = (upper + lower).merged()
        margin = self.cutout_margin * 1e6
        envelope = (
            raw.sized(round(margin / 0.001))
            + box(-w / 2 - margin, -h - g / 2 - margin, w / 2 + margin, h + g / 2 + margin)
        ).merged()
        if hasattr(type(self), "isolation_region"):
            envelope = self.isolation_region(w, h, g)
        template = (
            provider.junction(self.jj_width * 1e6, g)
            if provider
            else junction_template(round(self.jj_width * 1e6, 9), self.pdk_path, g)
        )
        cuts = kdb.Region()
        self.junctions = []
        for dx in (-self.squid_spacing * 1e6 / 2, self.squid_spacing * 1e6 / 2):
            cuts += move(template.cut, dx, 0)
            # Keep separate electrode identities for connectivity checks.
            junction = {
                key: move(getattr(template, key), x + dx, y)
                for key in ("metal", "cut", "patch", "overlap")
            }
            junction["electrodes"] = tuple(move(e, x + dx, y) for e in template.electrodes)
            self.junctions.append(junction)
            self.add_geometry(to_shapely(junction["metal"]), "junction")
            self.add_geometry(to_shapely(junction["patch"]), "patch")
        self.islands = tuple(
            to_shapely(move((island - cuts).merged(), x, y)) for island in (upper, lower)
        )
        self.envelope = to_shapely(move(envelope, x, y))
        for island in self.islands:
            self.add_geometry(island, "base_metal")
        self.add_geometry(self.envelope, "base_metal", subtract=True)
        self.add_refpoint("origin", (self.pos_x, self.pos_y))
        self.metadata = {
            "pdk_primitives": ["junctions.utils.draw_pad", "junctions.Manhattan"],
            "junction_count": 2,
            "patch_count": 4,
            "island_count": 2,
            "junction_width_nm": self.jj_width * 1e9,
            "island_dimensions_um": [w, h],
            "island_gap_um": g,
            "orientation": orientation,
        }

    def terminal(
        self: _QF36Owner,
        name: str,
        dx: float,
        dy: float,
        direction: float,
        node: str,
        role: str,
        interface: str = "capacitive",
    ) -> None:
        self.add_terminal(
            name,
            (self.pos_x + dx * 1e-6, self.pos_y + dy * 1e-6),
            direction,
            node=f"{self.name}.{node}",
            role=role,
            chip=self.chip,
            interface=interface,
            capabilities=("coupling",) if role == "capacitive" else (role,),
            unused="sealed" if role == "capacitive" else "internal",
        )

    def get_contact_points(self: _QF36Owner) -> dict[str, tuple[float, float]]:
        return {name: terminal.position for name, terminal in self.terminals.items()}
