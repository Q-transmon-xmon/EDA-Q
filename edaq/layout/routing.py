"""scpd-compatible ordered planar placement and routing policy."""

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from edaq.core.routing import RoutedComponent
from edaq.elements.qf36_geometry import rounded_path_length
from edaq.interfaces.connections import select_terminal
from edaq.layout.perimeter import _clean, plan_perimeter_fanout


@dataclass(frozen=True)
class RoutingPolicy:
    lane_pitch: float = 55e-6
    pad_pitch: float = 200e-6
    control_radius: float = 50e-6
    resonator_radius: float = 25e-6
    layout: str = "adaptive"
    package_x: float | None = None
    qubit_die: float | None = None
    carrier_die: float | None = None
    readout_base_hz: float = 6.1e9
    readout_step_hz: float = 0.12e9
    readout_frequencies: dict[str, float] = field(default_factory=dict)
    route_model: str = "cpw"
    package_layout: str = "auto"
    algorithm: str = "bands"

    def __post_init__(self):
        if self.algorithm not in {"bands", "geosynth"}:
            raise ValueError("Unknown routing algorithm; choose bands or geosynth")
        if self.layout not in {"adaptive", "fixed_v1"}:
            raise ValueError("Unknown routing layout")
        if self.package_layout not in {"auto", "four_sides", "two_sides"}:
            raise ValueError("Unknown package_layout; choose four_sides or two_sides")
        if self.package_layout == "auto":
            object.__setattr__(
                self, "package_layout", "two_sides" if self.layout == "fixed_v1" else "four_sides"
            )
        if self.layout == "fixed_v1" and self.package_layout == "four_sides":
            raise ValueError(
                "fixed_v1 reproduces the two-sided reference; use adaptive for four_sides"
            )
        dimensions = (self.lane_pitch, self.pad_pitch, self.control_radius, self.resonator_radius)
        if any(not math.isfinite(value) or value <= 0 for value in dimensions):
            raise ValueError("Routing dimensions must be finite and positive")
        frequencies = [self.readout_base_hz, *self.readout_frequencies.values()]
        if any(not math.isfinite(f) or f <= 0 for f in frequencies):
            raise ValueError("Readout frequencies must be finite and positive")
        if not math.isfinite(self.readout_step_hz) or self.readout_step_hz < 0:
            raise ValueError("Readout frequency step must be finite and nonnegative")


def cpw_route_factory(design, name, **options):
    from edaq.elements.transmission_lines.qf36_route import QF36Route

    return design.add_component(QF36Route, name, **options)


def _um(position):
    return tuple(round(v * 1e6, 3) for v in position)


def _resonator_points(x, y, span, inlet, *, compact=False, vertical_shift=0):
    left, right = x - span / 2, x + span / 2
    first_y, turn_y, step, end_y = (120, 200, 50, 625) if compact else (160, 320, 80, 1064.5)
    points = [inlet, (left, inlet[1]), (left, y + turn_y + vertical_shift)]
    for index in range(8):
        endpoint = right if index % 2 == 0 else left
        points.append((endpoint, y + turn_y + vertical_shift + step * index))
        if index < 7:
            points.append((endpoint, y + turn_y + vertical_shift + step * (index + 1)))
    points.extend([(left, y + end_y + vertical_shift), (left + 250, y + end_y + vertical_shift)])
    return points


def _route(
    design,
    name,
    role,
    points,
    package=(),
    *,
    target=None,
    radius=None,
    compact=False,
    factory=cpw_route_factory,
):
    profile = design.pdk.technology.profile(role)
    if radius is None:
        radius = profile.radius * 1e6
    radius = max(radius, profile.radius * 1e6)
    item = factory(
        design,
        name,
        chip="carrier",
        role=role,
        points=[[x * 1e-6, y * 1e-6] for x, y in points],
        package_ports=[[x * 1e-6, y * 1e-6] for x, y in package],
        width=profile.width,
        gap=profile.gap,
        radius=radius * 1e-6,
        target=target.component if target else "",
        target_terminal=target.name if target else "",
        launcher_style="v1" if compact else "tapered",
    )
    if not isinstance(item, RoutedComponent):
        raise ValueError(f"{name}: route adapter must implement RoutedComponent")
    return item


def _register_route(design, item, target, length):
    name, role = item.name, item.role
    design.add_net(
        name,
        role,
        [
            (name, "start"),
            (name, "end"),
            *((name, f"package_{i}") for i in range(len(item.package_ports))),
        ],
        chip="carrier",
        metadata={"unloaded_target_length_um": length},
    )
    if target:
        index = "start" if role == "resonator" else "end"
        design.connectivity.add_field_link(
            name + "_interface",
            (name, index),
            (target.component, target.name),
            kind=target.interface,
        )


def route_bands(design, devices, couplers, policy, *, route_factory=cpw_route_factory):
    """Build the ordered planar band layout."""
    _route_array(design, devices, couplers, policy, route_factory, geosynth=False)


def route_geosynth(design, devices, couplers, policy, *, route_factory=cpw_route_factory):
    """Synthesize carrier control paths with GeoSynth and the selected CPW adapter."""
    if policy.layout == "fixed_v1":
        raise ValueError("GeoSynth requires the adaptive layout with oriented CPW launchers")
    _route_array(design, devices, couplers, policy, route_factory, geosynth=True)


def _route_array(design, devices, couplers, policy, route_factory, *, geosynth):
    tech = design.pdk.technology
    unknown = set(policy.readout_frequencies) - {item.name for item in devices}
    if unknown:
        raise ValueError(f"Readout frequencies refer to unknown devices: {sorted(unknown)}")
    compact = policy.layout == "fixed_v1"
    profile_roles = {"drive", "resonator", "feedline"}
    profile_roles.update(
        t.role
        for c in [*devices, *couplers]
        for t in c.terminals.values()
        if t.interface == "inductive_projection"
    )
    profiles = [tech.profile(role) for role in profile_roles]
    lane = (
        max(policy.lane_pitch, max(p.width + 2 * p.gap for p in profiles) + tech.rules.min_space)
        * 1e6
    )
    pad_pitch = max(policy.pad_pitch * 1e6, 165 if compact else 160)
    rows = sorted({round(c.pos_y * 1e6, 3) for c in devices})
    # A horizontal bridge follows its qubits' control band even when its
    # capacitive terminals are offset from the qubit centers.
    coupling_bands = {
        c.name: min(rows, key=lambda y: abs(y - c.pos_y * 1e6))
        for c in couplers
        if not compact
        and getattr(c, "ends", None)
        and math.isclose(c.ends[0][2] % 180, 0, abs_tol=1e-6)
    }
    controls: dict[float, list[Any]] = {}
    for item in [*devices, *couplers]:
        for t in item.terminals.values():
            if t.role not in {"drive", "qubit_flux", "coupler_flux"}:
                continue
            expected = "capacitive_projection" if t.role == "drive" else "inductive_projection"
            if t.interface != expected:
                raise ValueError(f"{item.name}.{t.name}: band router requires {expected}")
            key = coupling_bands.get(item.name, round(item.pos_y * 1e6, 3))
            controls.setdefault(key, []).append(t)
    xextent = (
        max(
            abs(v)
            for c in [*devices, *couplers]
            for v in (c.get_bounding_box()[0], c.get_bounding_box()[2])
        )
        * 1e6
    )
    approach = 5000 if compact else xextent + 1260
    fanout = 6400 if compact else approach + 1750
    package_x = (
        policy.package_x * 1e6
        if policy.package_x is not None
        else (6900 if compact else fanout + 750)
    )
    if package_x <= fanout + (0 if compact else 350):
        raise ValueError("Package bank does not leave room for fanout and launchers")
    plan = []
    routes = []
    taps = []
    for y, terminals in sorted(controls.items()):
        vertical = y not in rows
        for side in (-1, 1):
            targets = []
            for t in terminals:
                x = t.position[0] * 1e6
                comp = design.get_component(t.component)
                bank = -1 if comp.pos_x < 0 else 1
                if abs(comp.pos_x) < 1e-9:
                    row = min(range(len(rows)), key=lambda i: abs(rows[i] - y))
                    bank = -1 if row % 2 == 0 else 1
                if bank == side:
                    targets.append(t)
            targets.sort(key=lambda t: -side * t.position[0])
            for index, t in enumerate(targets):
                tx, ty = _um(t.position)
                lane_y = y - (200 if vertical else 350) - index * lane
                pad_y = y + (250 if compact else 500 if vertical else 800) - index * pad_pitch
                pad = (side * package_x, pad_y)
                points = [
                    (side * (package_x - (0 if compact else 340)), pad_y),
                    (side * fanout, pad_y),
                    (side * approach, lane_y),
                    (tx, lane_y),
                    (tx, ty),
                ]
                suffix = "_XY" if t.role == "drive" else "_Z"
                route = _route(
                    design,
                    t.component + suffix,
                    t.role,
                    points,
                    [pad],
                    target=t,
                    radius=policy.control_radius * 1e6,
                    compact=compact,
                    factory=route_factory,
                )
                routes.append((route, t, None))
                plan.append(
                    {
                        "route": route.name,
                        "target": f"{t.component}.{t.name}",
                        "band_y_um": y,
                        "lane_y_um": lane_y,
                        "bank": side,
                    }
                )
    for row, y in enumerate(rows):
        group = sorted(
            (c for c in devices if abs(c.pos_y * 1e6 - y) < 0.001), key=lambda c: c.pos_x
        )
        targets = [select_terminal(c, "resonator", "capacitive_projection") for c in group]
        # Component-dependent readout height is propagated to the entire band.
        shift = 0 if compact else max(0, max(t.position[1] * 1e6 - y for t in targets) - 160)
        feed_profile, resonator_profile = tech.profile("feedline"), tech.profile("resonator")
        separation = (
            (feed_profile.width + resonator_profile.width) / 2
            + feed_profile.gap
            + resonator_profile.gap
            + tech.rules.min_space
        ) * 1e6
        feed_y = y + (680 if compact else 1064.5 + max(35.5, separation) + shift)
        feed = _route(
            design,
            f"RO{row}",
            "feedline",
            [
                (-package_x + (0 if compact else 340), feed_y),
                (package_x - (0 if compact else 340), feed_y),
            ],
            [(-package_x, feed_y), (package_x, feed_y)],
            compact=compact,
            factory=route_factory,
        )
        routes.append((feed, None, None))
        for col, (item, target) in enumerate(zip(group, targets, strict=True)):
            x = item.pos_x * 1e6
            frequency = policy.readout_frequencies.get(
                item.name, policy.readout_base_hz + policy.readout_step_hz * col
            )
            length = 299792458 / (2 * frequency * math.sqrt(tech.effective_permittivity)) * 1e6
            inlet = _um(target.position)
            low, high = (900.0, 1250.0) if compact else (500.0, 1800.0)
            radius = max(policy.resonator_radius, resonator_profile.radius) * 1e6

            def path(span, x=x, y=y, inlet=inlet, shift=shift):
                return _resonator_points(x, y, span, inlet, compact=compact, vertical_shift=shift)

            if (
                not rounded_path_length(path(low), radius)
                <= length
                <= rounded_path_length(path(high), radius)
            ):
                raise ValueError(f"{item.name}: requested resonator length does not fit its band")
            for _ in range(32):
                mid = (low + high) / 2
                if rounded_path_length(path(mid), radius) < length:
                    low = mid
                else:
                    high = mid
            resonator = _route(
                design,
                item.name + "_R",
                "resonator",
                path((low + high) / 2),
                target=target,
                radius=radius,
                compact=compact,
                factory=route_factory,
            )
            routes.append((resonator, target, length))
            tap = f"tap_{col}"
            feed.add_terminal(
                tap,
                (resonator.centerline_points[-1][0], feed_y * 1e-6),
                270,
                role="resonator_tap",
                interface="capacitive",
                node=feed.name,
            )
            taps.append((item.name + "_bus", (resonator.name, "end"), (feed.name, tap)))
    design.metadata["routing_plan"] = {
        "lane_pitch_um": lane,
        "package_x_um": package_x,
        "controls": plan,
        "policy": asdict(policy),
    }
    if geosynth:
        from edaq.layout.geosynth import _synthesize_controls

        _synthesize_controls(design, plan)
    if policy.package_layout == "four_sides":
        _perimeter_package(design, policy)
    for item, target, length in routes:
        _register_route(design, item, target, length)
    for name, left, right in taps:
        design.connectivity.add_field_link(name, left, right, kind="planar_capacitive")


def _perimeter_package(design, policy):
    """Keep internal paths/taps intact and rebuild only their package ends."""
    escapes, items = [], []
    for item in design.components.values():
        if not isinstance(item, RoutedComponent) or not item.package_ports:
            continue
        if not hasattr(item, "package_directions"):
            raise ValueError(
                f"{item.name}: four-edge packaging requires an oriented launcher adapter"
            )
        items.append(item)
        for i, pad in enumerate(item.package_ports):
            point = item.points[0 if i == 0 else -1]
            escapes.append(
                {
                    "name": f"{item.name}.package_{i}",
                    "position": point,
                    "side": "left" if pad[0] < 0 else "right",
                    "width": item.width,
                    "gap": item.gap,
                    "radius": item.radius,
                }
            )
    fanout = plan_perimeter_fanout(
        escapes,
        pad_pitch=max(policy.pad_pitch, 200e-6),
        min_space=design.pdk.technology.rules.min_space,
        minimum_die_size=design.chips["carrier"]["size"],
    )
    required = fanout["required_size_m"]
    if policy.carrier_die is not None and any(size > policy.carrier_die for size in required):
        raise ValueError(
            f"Four-edge package needs carrier size >= {required} m; increase carrier_die"
        )
    design.chips["carrier"]["size"] = tuple(
        max(a, b) for a, b in zip(design.chips["carrier"]["size"], required, strict=False)
    )
    for item in items:
        points, pads, directions = list(item.points), [], []
        # Additional feedline taps belong to the internal route and must survive.
        extra = {
            name: t
            for name, t in item.terminals.items()
            if name not in {"start", "end"} and not name.startswith("package_")
        }
        for i in range(len(item.package_ports)):
            spec = fanout["ports"][f"{item.name}.package_{i}"]
            path = spec["points_m"]
            points = list(reversed(path)) + points[1:] if i == 0 else points[:-1] + path
            angle = math.radians(spec["direction"])
            x, y = spec["position"]
            pads.append((x - 350e-6 * math.cos(angle), y - 350e-6 * math.sin(angle)))
            directions.append(spec["direction"])
        item.update_options(
            points=_clean(points), package_ports=pads, package_directions=directions
        )
        for _name, t in extra.items():
            values = asdict(t)
            values.pop("component")
            item.add_terminal(**values)
    design.metadata["package_fanout"] = fanout
