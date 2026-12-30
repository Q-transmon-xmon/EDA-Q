"""Shared PDK-guided composition of native devices using v4 connection plans.

The native session owns construction dependencies. Electrical pins remain
electrical; internal/field coupling regions are explicit and uncalibrated.
Successful routing means checked planar geometry, never EM or process release.
"""

import copy
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from edaq.core import Design
from edaq.core.connectivity import Endpoint
from edaq.interfaces import ConnectionPlan, PortBinding
from edaq.pdk.technology import require_backend

from ._constrained_routing import (
    _LayoutPreflightError,
    _report_markers,
    _route_length,
    _RouteError,
    _select_points,
)


def _envelope(rows):
    return unary_union([r["geometry"] for r in rows if not r["helper"]])


def _signal(rows, layer, chip):
    return unary_union(
        [
            r["geometry"]
            for r in rows
            if not r["helper"] and not r["subtract"] and r["layer"] == layer and r["chip"] == chip
        ]
    )


def _unique_plans(plans):
    plans = tuple(plans)
    if not plans or len({p.name for p in plans}) != len(plans):
        raise ValueError("Routing group requires at least one plan and unique names")
    return plans


class NativeLayout:
    """A shared native assembly, PDK-bound ports and conservative planar router.

    All catalog devices can be added, including dependency-bearing QRoutes.
    Routing needs two real compatible electrical pins; field coupling needs
    explicit native geometry names. Pinless shapes/JJs need a device adapter
    before they can serve as electrical endpoints. Dimensions are SI metres
    except inside the upstream ``options`` mapping.
    """

    _route_model: ClassVar[str]
    _metadata_key: ClassVar[str]
    _default_provider: ClassVar[Callable[..., Any]]
    _import_component: ClassVar[Callable[..., Any]]

    def _new_session(self, variables: dict[str, Any] | None) -> Any:
        raise NotImplementedError

    def _default_bindings(self) -> dict[str, str]:
        raise NotImplementedError

    def _geometry(self, cell: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _delete(self, name: str) -> None:
        raise NotImplementedError

    def _internal_links(self, cell: Any) -> tuple[dict[str, Any], ...]:
        raise NotImplementedError

    def _route_options(
        self, points: list[tuple[float, float]], profile: Any, pin: dict[str, Any]
    ) -> dict[str, Any]:
        raise NotImplementedError

    def _prepare_route_cell(self, cell, profile, pins):
        """Let the process adapter resolve the actual joint on its mask grid."""

    def _connect_native(self, endpoint: tuple[str, str], name: str, port: str) -> None:
        raise NotImplementedError

    def _write_geometry(self, path: Path) -> dict[str, Any]:
        raise NotImplementedError

    def __init__(
        self,
        provider=None,
        *,
        name="metal_composition",
        chip_size=(10e-3, 10e-3),
        variables=None,
        layer_bindings=None,
    ):
        self.provider = provider or self._default_provider()
        require_backend(self.provider)
        if len(chip_size) != 2 or any(not math.isfinite(v) or v <= 0 for v in chip_size):
            raise ValueError("Chip size must contain two finite positive SI lengths")
        self.name, self.chip_size = name, tuple(chip_size)
        self.session = self._new_session(variables)
        self.layer_bindings = dict(layer_bindings or self._default_bindings())
        targets = [self.provider.technology.layers.get(v) for v in self.layer_bindings.values()]
        if any(v is None for v in targets):
            raise ValueError("Every native layer binding must name a declared PDK layer")
        if len({(v.layer, v.datatype) for v in targets}) != len(targets):
            raise ValueError("Native layers cannot be collapsed onto one PDK mask")
        self.cells, self.routes, self.couplings = {}, [], []
        self._specs, self._bindings = {}, {}

    def add(self, identifier, name, *, options=None, role=None, terminal_bindings=None):
        """Add any catalog model in the shared session with explicit layer bindings.

        ``role`` applies the PDK CPW width/gap to supported native options.
        QRoute ``pin_inputs`` must reference previously added native components.
        Unmapped multilayer devices are rejected rather than flattened.
        """
        self.provider.technology.require_model(identifier)
        if name in self.cells:
            raise ValueError(f"Duplicate component {name!r}")
        options = self.provider.component_options(identifier, role=role, options=options)
        cell = self.session.create(identifier, name=name, options=options)
        try:
            rows = self._geometry(cell)
            self._check_layers(rows)
            bindings = copy.deepcopy(terminal_bindings or {})
            pins = {p["name"] for p in cell.ports()}
            if set(bindings) - pins:
                raise ValueError(f"{name}: binding refers to absent native pins")
            if any(not r["geometry"].is_valid and r["geometry"].area > 0 for r in rows):
                raise ValueError(f"{name}: invalid native geometry")
            record = None
            inputs = options.get("pin_inputs", {})
            if {"start_pin", "end_pin"} <= inputs.keys():
                endpoints = tuple(
                    (inputs[k]["component"], inputs[k]["pin"]) for k in ("start_pin", "end_pin")
                )
                for endpoint in endpoints:
                    self._pin(endpoint)
                record = {
                    "name": name,
                    "endpoints": endpoints,
                    "role": role or "electrical",
                    "native_route": True,
                }
        except Exception:
            self._delete(name)
            raise
        self.cells[name], self._bindings[name] = cell, bindings
        self._specs[name] = {
            "identifier": identifier,
            "options": copy.deepcopy(options),
            "role": role,
            "terminal_bindings": bindings,
        }
        if record:
            self.routes.append(record)
        return cell

    def _check_layers(self, rows):
        for row in rows:
            if row["helper"]:
                continue
            semantic = self.layer_bindings.get(str(row["layer"]))
            if semantic not in self.provider.technology.layers:
                raise ValueError(f"Native layer {row['layer']} has no explicit PDK layer binding")

    def _pin(self, endpoint):
        endpoint = endpoint if isinstance(endpoint, Endpoint) else Endpoint(*endpoint)
        if endpoint.component not in self.cells:
            raise ValueError(f"Unknown component {endpoint.component!r}")
        pins = {p["name"]: p for p in self.cells[endpoint.component].ports()}
        if endpoint.terminal not in pins:
            raise ValueError(
                f"{endpoint.component}.{endpoint.terminal}: no native pin; a device adapter is required"
            )
        pin = pins[endpoint.terminal]
        if pin.get("interface", "electrical") != "electrical":
            raise ValueError(f"{endpoint}: reference marker is not an electrical routing endpoint")
        # A pin without a native conductor is a boundary marker (open/short),
        # not evidence of a routable signal electrode.
        parts = self._geometry(self.cells[endpoint.component])
        signal = unary_union(
            [
                r["geometry"]
                for r in parts
                if not r["helper"] and not r["subtract"] and r["chip"] == pin["chip"]
            ]
        )
        termination = self._pin_termination(self.cells[endpoint.component])
        if termination is not None:
            layer, kind = termination
            return {
                **pin,
                "layer": layer,
                "termination": kind,
            }
        if signal.distance(Point(pin["position"])) > 2e-9 or signal.is_empty:
            raise ValueError(
                f"{endpoint.component}.{endpoint.terminal}: pin has no signal conductor; termination/device adapter required"
            )
        layers = {
            r["layer"]
            for r in parts
            if not r["helper"]
            and not r["subtract"]
            and r["chip"] == pin["chip"]
            and r["geometry"].distance(Point(pin["position"])) <= 2e-9
        }
        if len(layers) != 1:
            raise ValueError(f"{endpoint}: ambiguous pin metal layer")
        return {**pin, "layer": layers.pop()}

    def _pin_termination(self, cell):
        """Return a native endpoint's (layer, kind) only when its adapter knows it."""
        return None

    def place_topology(self, graph, devices, *, pitch=None, route_plans=(), terminations=None):
        """Place selected native devices at logical topology positions atomically.

        ``devices`` maps every graph node to identifier/options/role/bindings.
        Automatic pitch derives from measured native envelopes and PDK routing
        clearance. Explicit pins and coupling intent remain separate plans.
        Requires an empty assembly and a topology with positions.
        """
        if self.cells or set(devices) != set(graph.nodes) or not graph.positions:
            raise ValueError(
                "Placement needs an empty layout, logical positions and exactly one device per node"
            )
        staged = type(self)(
            self.provider,
            name=self.name,
            chip_size=self.chip_size,
            variables=dict(self.session.design.variables),
            layer_bindings=self.layer_bindings,
        )
        for name in graph.nodes:
            item = devices[name]
            cls = self.provider.catalog.component_class(item["identifier"])
            if (
                any(base.__name__ == "QRoute" for base in cls.__mro__)
                or item["identifier"] == self._route_model
            ):
                raise ValueError(
                    "Topology placement accepts devices; add dependency/absolute-point routes afterwards"
                )
            staged.add(
                item["identifier"],
                name,
                options=item.get("options"),
                role=item.get("role"),
                terminal_bindings=item.get("terminal_bindings"),
            )
        if route_plans or terminations:
            preflight = staged.preflight(route_plans, terminations=terminations)
            if not preflight["passed"]:
                raise _LayoutPreflightError(
                    preflight, "Native port/PDK preflight failed before placement"
                )
        dimensions = [
            _envelope(self._geometry(c)).bounds
            for c in staged.cells.values()
            if not _envelope(self._geometry(c)).is_empty
        ]
        extent = max((max(b[2] - b[0], b[3] - b[1]) for b in dimensions), default=0)
        clearance = max(
            (2 * p.radius + p.width + 2 * p.gap for p in self.provider.technology.cpw.values()),
            default=0,
        )
        if pitch is None:
            logical = list(graph.positions.values())
            distance = min(
                (
                    max(abs(a[0] - b[0]), abs(a[1] - b[1]))
                    for i, a in enumerate(logical)
                    for b in logical[i + 1 :]
                ),
                default=1,
            )
            pitch = (extent + 2 * clearance + self.provider.technology.rules.min_space) / distance
        if not math.isfinite(pitch) or pitch <= 0:
            raise ValueError("Placement pitch must be a finite positive SI length")
        center = tuple(
            (
                min(p[i] for p in graph.positions.values())
                + max(p[i] for p in graph.positions.values())
            )
            / 2
            for i in (0, 1)
        )
        final = type(self)(
            self.provider,
            name=self.name,
            chip_size=self.chip_size,
            variables=dict(self.session.design.variables),
            layer_bindings=self.layer_bindings,
        )
        for name in graph.nodes:
            spec = staged._specs[name]
            bounds = _envelope(staged._geometry(staged.cells[name])).bounds
            offset = tuple((bounds[i] + bounds[i + 2]) / 2 if bounds else 0 for i in (0, 1))
            old = staged.cells[name].component.parse_options()
            position = tuple(
                (graph.positions[name][i] - center[i]) * pitch - offset[i] for i in (0, 1)
            )
            options = {
                **spec["options"],
                "pos_x": f"{float(old.pos_x) * self.session.scale + position[0]}m",
                "pos_y": f"{float(old.pos_y) * self.session.scale + position[1]}m",
            }
            final.add(
                spec["identifier"],
                name,
                options=options,
                role=spec.get("role"),
                terminal_bindings=spec["terminal_bindings"],
            )
        report = final.verify()
        if not report["geometry_passed"]:
            raise ValueError("; ".join(report["errors"]))
        self.__dict__.update(final.__dict__)
        return {
            name: tuple(
                float(self.cells[name].component.parse_options()[key]) * self.session.scale
                for key in ("pos_x", "pos_y")
            )
            for name in graph.nodes
        }

    def replace(self, name, identifier=None, *, options=None):
        """Transactionally rebuild a device and native dependencies before routing.

        Existing pins are never silently renamed. After routes or coupling
        intents exist, rebuild a new layout so connection plans are revalidated.
        """
        if self.routes or self.couplings:
            raise ValueError(
                "Replace before routing/coupling; rebuild the assembly to revalidate plans"
            )
        if name not in self._specs:
            raise ValueError(f"Unknown component {name!r}")
        specs = copy.deepcopy(self._specs)
        spec = specs[name]
        if identifier is not None and identifier != spec["identifier"]:
            pose = {
                key: value
                for key, value in spec["options"].items()
                if key in {"pos_x", "pos_y", "orientation", "chip"}
            }
            spec["identifier"], spec["options"] = identifier, pose
        spec["options"].update(options or {})
        rebuilt = type(self)(
            self.provider,
            name=self.name,
            chip_size=self.chip_size,
            variables=dict(self.session.design.variables),
            layer_bindings=self.layer_bindings,
        )
        for key, item in specs.items():
            rebuilt.add(
                item["identifier"],
                key,
                options=item["options"],
                role=item.get("role"),
                terminal_bindings=item["terminal_bindings"],
            )
        self.__dict__.update(rebuilt.__dict__)
        return self.cells[name]

    def interfaces(self, name):
        """Inspect actual native pins, physical regions and PDK endpoint compatibility.

        Reports every pin, including unsupported access, rather than guessing a
        drive/flux role from a class or pin name. ``regions`` may be selected
        explicitly in couple(); these are geometric surfaces, not new pins.
        """
        cell = self.cells[name]
        pins = []
        for pin in cell.ports():
            try:
                physical = self._pin((name, pin["name"]))
                reason = None
            except ValueError as exc:
                physical, reason = pin, str(exc)
            roles = [
                role
                for role, cpw in self.provider.technology.cpw.items()
                if abs(pin["width"] - cpw.width) <= 1e-9 and abs(pin["gap"] - cpw.gap) <= 1e-9
            ]
            pins.append(
                {
                    **physical,
                    "binding": copy.deepcopy(self._bindings[name].get(pin["name"], {})),
                    "pdk_cross_sections": roles,
                    "access_error": reason,
                }
            )
        return {
            "identifier": cell.identifier,
            "pins": pins,
            "regions": [
                {
                    "name": r["name"],
                    "chip": r["chip"],
                    "layer": r["layer"],
                    "bounds_m": r["geometry"].bounds,
                }
                for r in self._geometry(cell)
                if not r["helper"] and not r["subtract"] and r["geometry"].area > 0
            ],
            "calibrated": False,
        }

    def align(self, moving, target, *, distance=None):
        """Rotate/translate a device so two real pins face across a PDK-sized lane.

        Both endpoints are (component, pin). Run before routes or field intents.
        ``distance`` is the SI separation between pin faces; the default leaves
        four route radii. This places interfaces, not a calibrated field gap.
        """
        a, b = self._pin(moving), self._pin(target)
        if moving[0] == target[0] or a["chip"] != b["chip"] or a["layer"] != b["layer"]:
            raise ValueError("Pin alignment requires two devices on one chip and native layer")
        if distance is None:
            distance = 4 * max(p.radius for p in self.provider.technology.cpw.values())
        if not math.isfinite(distance) or distance <= 0:
            raise ValueError("Pin separation must be a finite positive SI length")
        delta = (b["direction"] + 180 - a["direction"]) % 360
        parsed = self.cells[moving[0]].component.parse_options()
        origin = float(parsed.pos_x) * self.session.scale, float(parsed.pos_y) * self.session.scale
        local = tuple(a["position"][i] - origin[i] for i in (0, 1))
        angle, normal = math.radians(delta), math.radians(b["direction"])
        rotated = (
            local[0] * math.cos(angle) - local[1] * math.sin(angle),
            local[0] * math.sin(angle) + local[1] * math.cos(angle),
        )
        position = tuple(
            b["position"][i] + distance * (math.cos(normal), math.sin(normal))[i] - rotated[i]
            for i in (0, 1)
        )
        return self.replace(
            moving[0],
            options={
                "pos_x": f"{position[0]}m",
                "pos_y": f"{position[1]}m",
                "orientation": (float(parsed.orientation) + delta) % 360,
            },
        )

    def connect(self, name, left, right, *, role="feedline"):
        """Create a v4 ConnectionPlan for two electrical native endpoints and route it."""
        plan = ConnectionPlan(
            name,
            PortBinding(Endpoint(*left), role, "electrical"),
            PortBinding(Endpoint(*right), role, "electrical"),
            route_model=self._route_model,
            mechanism="electrical",
        )
        return self.route(plan)

    def _route_inputs(self, plan):
        if plan.mechanism != "electrical":
            raise ValueError("Route real electrical pins; use couple() for native field regions")
        if plan.route_model != self._route_model:
            raise ValueError(
                f"Automatic composition routing uses {self._route_model}; use add() for native routes"
            )
        a, b = [self._pin(e) for e in plan.endpoints]
        if a["chip"] != b["chip"] or a["layer"] != b["layer"]:
            raise _RouteError(
                "needs_transition",
                f"{plan.name}: cross-chip/layer route needs an explicit PDK transition",
            )
        if plan.left.role != plan.right.role:
            raise ValueError("A route requires one PDK signal role")
        profile = self.provider.technology.profile(plan.left.role)
        for binding, pin in zip((plan.left, plan.right), (a, b), strict=True):
            annotated = self._bindings[binding.endpoint.component].get(
                binding.endpoint.terminal, {}
            )
            if (
                annotated.get("role")
                and annotated["role"] != binding.role
                and binding.role not in annotated.get("capabilities", ())
            ):
                raise ValueError(f"{binding.endpoint}: functional role is incompatible")
            if abs(pin["width"] - profile.width) > 1e-9 or abs(pin["gap"] - profile.gap) > 1e-9:
                raise _RouteError(
                    "needs_taper",
                    f"{binding.endpoint}: PDK cross-section mismatch; explicit taper/device options required",
                )
        return a, b, profile

    def _diagnostic(self, plan, exc):
        pins: list[dict] = []
        for ep in plan.endpoints:
            cell = self.cells.get(ep.component)
            if cell is not None:
                pins.extend(p for p in cell.ports() if p["name"] == ep.terminal)
        return {
            "code": getattr(exc, "code", "incompatible_port"),
            "route": plan.name,
            "endpoints": [(e.component, e.terminal) for e in plan.endpoints],
            "positions_m": [p["position"] for p in pins],
            "chip": pins[0]["chip"] if pins else None,
            "message": str(exc),
            **getattr(exc, "details", {}),
        }

    def preflight(self, plans, *, terminations=None):
        """Check actual pin, role, cross-section, layer and end-treatment requirements.

        Call on a staging assembly before placement or routing. Repeated pins
        require an explicit tee. Declared unused ports must match an available
        native open/ground termination, or be omitted by a sealed model.
        """
        plans = tuple(plans)
        issues = []
        used = {tuple(ep) for route in self.routes for ep in route["endpoints"]}
        for plan in plans:
            try:
                self._route_inputs(plan)
                endpoints = {(ep.component, ep.terminal) for ep in plan.endpoints}
                repeated = endpoints & used
                if repeated or len(endpoints) != 2:
                    raise _RouteError(
                        "port_capacity", f"{sorted(repeated or endpoints)}: use an explicit tee"
                    )
                used.update(endpoints)
            except ValueError as exc:
                issues.append(self._diagnostic(plan, exc))
        for (component, pin), policy in (terminations or {}).items():
            occupied = (component, pin) in used
            cell = self.cells.get(component)
            native = {p["name"] for p in cell.ports()} if cell else set()
            end = self._pin_termination(cell) if cell else None
            compatible = (
                occupied
                if policy == "required"
                else (
                    not occupied and cell is not None and pin not in native
                    if policy == "sealed"
                    else not occupied and pin in native and end is not None and end[1] == policy
                )
            )
            if not compatible:
                issues.append(
                    {
                        "code": "termination",
                        "component": component,
                        "terminal": pin,
                        "message": f"{component}.{pin}: unsupported {policy} termination",
                    }
                )
        return {"passed": not issues, "issues": issues, "routes_checked": len(plans)}

    def _fork_routes(self):
        staged = type(self)(
            self.provider,
            name=self.name,
            chip_size=self.chip_size,
            variables=dict(self.session.design.variables),
            layer_bindings=self.layer_bindings,
        )
        for name, spec in self._specs.items():
            staged.add(
                spec["identifier"],
                name,
                options=spec["options"],
                role=spec.get("role"),
                terminal_bindings=spec["terminal_bindings"],
            )
        staged.routes = copy.deepcopy(self.routes)
        staged.couplings = copy.deepcopy(self.couplings)
        for record in staged.routes:
            if "plan" in record:
                a, b, profile = staged._route_inputs(record["plan"])
                staged._prepare_route_cell(staged.cells[record["name"]], profile, (a, b))
                for port, endpoint in zip(("start", "end"), record["endpoints"], strict=True):
                    staged._connect_native(endpoint, record["name"], port)
        return staged

    def route_group(
        self,
        plans,
        *,
        constraints=None,
        keepouts=(),
        max_attempts=4,
        matched_groups=(),
        markers=None,
        marker_cell=None,
    ):
        """Route a batch atomically with bounded rip-up and deterministic reordering.

        Existing routes stay locked. Each attempt rebuilds just the batch in a
        fresh staging assembly. SI constraints accept "waypoints_m",
        "fixed_points_m", "length_m", "tolerance_m", and "diagonal".
        Matched groups use explicit target lengths and pairwise tolerances.
        """
        plans = {plan.name: plan for plan in _unique_plans(plans)}
        constraints = copy.deepcopy(constraints or {})
        if set(constraints) - plans.keys():
            raise ValueError("Route constraints refer to an unknown plan")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        groups = tuple(matched_groups)
        keepouts = tuple(keepouts)
        for group in groups:
            members = group["routes"]
            if len(set(members)) < 2 or set(members) - plans.keys():
                raise ValueError("Length matching group needs at least two distinct known routes")
            target, tolerance = group["length_m"], group["tolerance_m"]
            if (
                not math.isfinite(target)
                or target <= 0
                or not math.isfinite(tolerance)
                or tolerance < 0
            ):
                raise ValueError(
                    "Length matching requires positive length and nonnegative tolerance"
                )
            for name in members:
                options = constraints.setdefault(name, {})
                if "length_m" in options and options["length_m"] != target:
                    raise ValueError(f"{name}: conflicting target lengths")
                options["length_m"] = target
                options["tolerance_m"] = min(
                    options.get("tolerance_m", tolerance / 2), tolerance / 2
                )
        result = self.preflight(plans.values())
        result.update(attempts=[], lengths_m={}, locked_routes=[r["name"] for r in self.routes])
        if result["passed"]:
            order = tuple(plans)
            tried: set[tuple[str, ...]] = set()
            candidates = [order, tuple(reversed(order))]
            while candidates and len(tried) < max_attempts:
                order = candidates.pop(0)
                if order in tried:
                    continue
                tried.add(order)
                staged = self._fork_routes()
                failure = None
                for name in order:
                    try:
                        staged.route(
                            plans[name], constraint=constraints.get(name), keepouts=keepouts
                        )
                    except ValueError as exc:
                        failure = staged._diagnostic(plans[name], exc)
                        candidates.insert(0, (name, *(n for n in order if n != name)))
                        break
                result["attempts"].append({"order": order, "failure": failure})
                if failure is None:
                    result["lengths_m"] = {
                        r["name"]: r["length_m"] for r in staged.routes if r["name"] in plans
                    }
                    self.__dict__.update(staged.__dict__)
                    break
                result["issues"] = [failure]
            result["passed"] = (
                bool(result["attempts"]) and result["attempts"][-1]["failure"] is None
            )
            if result["passed"]:
                result["issues"] = []
        if markers is not None:
            _report_markers(markers, result["issues"], marker_cell)
        return result

    def route(self, plan, *, constraint=None, keepouts=()):
        """Route one compatible electrical plan with native geometry checks."""
        a, b, profile = self._route_inputs(plan)
        occupied = {tuple(e) for r in self.routes for e in r["endpoints"]}
        if any((e.component, e.terminal) in occupied for e in plan.endpoints):
            raise ValueError(f"{plan.name}: endpoint already used; introduce an explicit tee")
        spacing = self.provider.technology.rules.min_space
        clearance = profile.width / 2 + profile.gap + spacing
        rows = {name: self._geometry(cell) for name, cell in self.cells.items()}
        relevant = {
            name: [r for r in group if r["chip"] == a["chip"] and r["layer"] == a["layer"]]
            for name, group in rows.items()
        }
        obstacles = {
            name: _envelope(group).buffer(clearance, join_style=2)
            for name, group in relevant.items()
            if not _envelope(group).is_empty
        }
        keepout_regions = []
        for i, item in enumerate(keepouts):
            if (
                item.get("chip", a["chip"]) != a["chip"]
                or item.get("layer", a["layer"]) != a["layer"]
            ):
                continue
            bounds_m = item["bounds_m"]
            if (
                len(bounds_m) != 4
                or not all(math.isfinite(x) for x in bounds_m)
                or (bounds_m[0] >= bounds_m[2] or bounds_m[1] >= bounds_m[3])
            ):
                raise ValueError("Keepout bounds must contain a finite positive-area rectangle")
            keepout_regions.append(box(*bounds_m))
            obstacles[f"keepout:{item.get('name', i)}"] = keepout_regions[-1].buffer(
                clearance, join_style=2
            )
        access = []
        for endpoint, pin in zip(plan.endpoints, (a, b), strict=True):
            angle = math.radians(pin["direction"])
            normal = math.cos(angle), math.sin(angle)
            own = obstacles.get(endpoint.component, Point(pin["position"]))
            for step in range(2, 102):
                distance = step * profile.radius
                position = tuple(pin["position"][i] + distance * normal[i] for i in (0, 1))
                if not own.buffer(profile.radius + 5e-9).covers(Point(position)):
                    break
            else:
                raise ValueError(f"{endpoint}: cannot escape native device envelope")
            segment = LineString([pin["position"], position])
            for other, obstacle in obstacles.items():
                if other != endpoint.component and segment.intersects(obstacle):
                    raise _RouteError(
                        "blocked_access",
                        f"{endpoint}: access blocked by {other}; change placement",
                        blocking_components=[other],
                        obstacle_bounds_m=[obstacle.bounds],
                    )
            # Check the access stub against every other metal piece of its own
            # component, so an interior pin cannot route through a qubit island.
            signal = _signal(relevant[endpoint.component], a["layer"], a["chip"])
            contact = Point(pin["position"]).buffer(clearance + 2e-9)
            if (
                segment.buffer(profile.width / 2 + profile.gap)
                .difference(contact)
                .intersects(signal)
            ):
                raise ValueError(f"{endpoint}: outward access crosses native device metal")
            access.append(position)
        margin = clearance + profile.radius
        w, h = self.chip_size
        bounds = (-w / 2 + margin, -h / 2 + margin, w / 2 - margin, h / 2 - margin)
        points = _select_points(
            a["position"],
            b["position"],
            access,
            profile.radius,
            clearance,
            obstacles,
            bounds,
            constraint or {},
        )
        length = _route_length(points, profile.radius)
        cell = self.add(
            plan.route_model,
            plan.name,
            options=self._route_options(points, profile, a),
        )
        record = {
            "name": plan.name,
            "endpoints": tuple((e.component, e.terminal) for e in plan.endpoints),
            "role": plan.left.role,
            "points_m": points,
            "length_m": length,
            "plan": plan,
        }
        self.routes.append(record)
        try:
            self._prepare_route_cell(cell, profile, (a, b))
            errors = self.verify()["errors"]
            envelope = _envelope(self._geometry(cell))
            if any(envelope.distance(zone) < spacing - 2e-9 for zone in keepout_regions):
                errors.append(f"{plan.name}: rendered CPW violates keepout clearance")
            if not errors:
                for port, endpoint in zip(("start", "end"), record["endpoints"], strict=True):
                    self._connect_native(endpoint, plan.name, port)
        except Exception:
            self.routes.pop()
            self.cells.pop(plan.name)
            self._specs.pop(plan.name)
            self._bindings.pop(plan.name)
            self._delete(plan.name)
            raise
        if errors:
            self.routes.pop()
            self.cells.pop(plan.name)
            self._specs.pop(plan.name)
            self._bindings.pop(plan.name)
            self._delete(plan.name)
            raise ValueError("; ".join(errors))
        return cell

    def couple(self, name, left, right, *, mechanism="capacitive", maximum_gap=None):
        """Record coupling between (component, native geometry name) regions.

        This is an explicit geometric design intent, with an optional SI gap
        bound. It is not a fabricated capacitance, mutual inductance or solved
        coupling rate. Electrical pins are never relabelled as island surfaces.
        """
        if mechanism not in {"capacitive", "inductive"}:
            raise ValueError("Native-region coupling must be capacitive or inductive")
        if any(c["name"] == name for c in self.couplings):
            raise ValueError(f"Duplicate coupling intent {name}")
        regions, provenance = [], []
        for component, geometry in (left, right):
            group = [
                r
                for r in self._geometry(self.cells[component])
                if r["name"] == geometry and not r["helper"] and not r["subtract"]
            ]
            if not group or any(r["geometry"].area <= 0 for r in group):
                raise ValueError(f"{component}.{geometry}: no physical signal region")
            regions.append(unary_union([r["geometry"] for r in group]))
            provenance.append({(r["chip"], r["layer"]) for r in group})
        if not provenance[0] == provenance[1] or len(provenance[0]) != 1:
            raise ValueError("Cross-chip/layer coupling needs an explicit field/stackup adapter")
        gap = regions[0].distance(regions[1])
        minimum = self.provider.technology.rules.min_space
        if gap < minimum - 2e-9:
            raise ValueError("Coupling regions touch or violate PDK spacing")
        if maximum_gap is not None and (
            not math.isfinite(maximum_gap) or maximum_gap <= 0 or gap > maximum_gap
        ):
            raise ValueError(f"{name}: coupling gap {gap:g} m exceeds the requested bound")
        record = {
            "name": name,
            "left": tuple(left),
            "right": tuple(right),
            "mechanism": mechanism,
            "gap_m": gap,
            "maximum_gap_m": maximum_gap,
            "calibrated": False,
        }
        self.couplings.append(record)
        return record

    def _route_errors(self, record):
        errors = []
        cell = self.cells[record["name"]]
        pins = {p["name"]: p for p in cell.ports()}
        group = self._geometry(cell)
        endpoint_uses = [tuple(e) for r in self.routes for e in r["endpoints"]]
        for port, endpoint in zip(("start", "end"), record["endpoints"], strict=True):
            target = self._pin(endpoint)
            if endpoint_uses.count(tuple(endpoint)) > 1:
                errors.append(f"{endpoint}: endpoint reused; an explicit tee is required")
            actual = pins.get(port)
            if actual is None:
                errors.append(f"{record['name']}: missing {port} pin")
                continue
            if math.dist(actual["position"], target["position"]) > 2e-9:
                errors.append(f"{record['name']}.{port}: endpoint moved")
            if abs((actual["direction"] - target["direction"]) % 360 - 180) > 1e-5:
                errors.append(f"{record['name']}.{port}: endpoint normal mismatch")
            if (
                abs(actual["width"] - target["width"]) > 1e-9
                or abs(actual["gap"] - target["gap"]) > 1e-9
            ):
                errors.append(f"{record['name']}.{port}: endpoint cross-section mismatch")
            if record["role"] in self.provider.technology.cpw:
                profile = self.provider.technology.profile(record["role"])
                if (
                    abs(actual["width"] - profile.width) > 1e-9
                    or abs(actual["gap"] - profile.gap) > 1e-9
                ):
                    errors.append(f"{record['name']}.{port}: current PDK cross-section mismatch")
            conductor = _signal(group, target["layer"], target["chip"])
            if conductor.is_empty or conductor.geom_type != "Polygon":
                errors.append(f"{record['name']}: disconnected route conductor")
            elif conductor.distance(Point(target["position"])) > 2e-9:
                errors.append(f"{record['name']}.{port}: physical open joint")
        return errors

    def verify(self):
        """Check current native geometry, pins, route envelopes, spacing and bounds.

        Checks geometry between components, not process-specific intradevice
        DRC, JJ masks, ground return, capacitance or EM qualification.
        """
        errors, rows = [], {n: self._geometry(c) for n, c in self.cells.items()}
        w, h = self.chip_size
        boundary = box(-w / 2, -h / 2, w / 2, h / 2).buffer(2e-9)
        for name, group in rows.items():
            try:
                self._check_layers(group)
            except ValueError as exc:
                errors.append(f"{name}: {exc}")
            if any(
                not r["geometry"].is_valid or not boundary.covers(r["geometry"])
                for r in group
                if not r["helper"] and r["geometry"].area > 0
            ):
                errors.append(f"{name}: invalid/out-of-die geometry")
        for record in self.routes:
            try:
                errors.extend(self._route_errors(record))
            except (KeyError, ValueError) as exc:
                errors.append(str(exc))
        # Re-evaluate field intents against current geometry; a native rebuild
        # must not silently keep a stale coupling gap.
        for coupling in self.couplings:
            try:
                shapes = [
                    unary_union(
                        [
                            r["geometry"]
                            for r in rows[component]
                            if r["name"] == region and not r["helper"] and not r["subtract"]
                        ]
                    )
                    for component, region in (coupling["left"], coupling["right"])
                ]
                if (
                    any(g.is_empty for g in shapes)
                    or abs(shapes[0].distance(shapes[1]) - coupling["gap_m"]) > 2e-9
                ):
                    errors.append(
                        f"{coupling['name']}: native coupling region changed; rebuild intent"
                    )
            except KeyError as exc:
                errors.append(f"{coupling['name']}: missing coupling component: {exc}")
        spacing = self.provider.technology.rules.min_space
        allowed: dict[frozenset[tuple[str, str]], Any] = {}
        for record in self.routes:
            for endpoint in record["endpoints"]:
                try:
                    pin = self._pin(endpoint)
                except (KeyError, ValueError) as exc:
                    errors.append(str(exc))
                    continue
                key = frozenset((record["name"], endpoint[0]))
                window = Point(pin["position"]).buffer(pin["width"] + 2 * pin["gap"] + spacing)
                allowed[key] = allowed.get(key, Point().buffer(0)).union(window)
        names = list(rows)
        pairs = 0
        for i, name in enumerate(names):
            for other in names[i + 1 :]:
                for chip, layer in {(r["chip"], r["layer"]) for r in rows[name]}:
                    first, second = (
                        _signal(rows[name], layer, chip),
                        _signal(rows[other], layer, chip),
                    )
                    if first.is_empty or second.is_empty:
                        continue
                    pairs += 1
                    contact = allowed.get(frozenset((name, other)))
                    proximity = first.buffer(spacing - 2e-9).intersection(second)
                    if contact is not None:
                        proximity = proximity.difference(contact)
                    if not proximity.is_empty:
                        errors.append(f"{name}/{other}: unintended conductor proximity/crossing")
                    # CPW slots are also reserved: no unrelated device may
                    # occupy a routed gap even when its signal metal clears.
                    if contact is None and any(r["name"] in {name, other} for r in self.routes):
                        if _envelope(
                            [r for r in rows[name] if r["chip"] == chip and r["layer"] == layer]
                        ).intersects(second) or _envelope(
                            [r for r in rows[other] if r["chip"] == chip and r["layer"] == layer]
                        ).intersects(
                            first
                        ):
                            errors.append(f"{name}/{other}: CPW envelope collision")
        termination_checks = 0
        for record in self.routes:
            for endpoint in record["endpoints"]:
                try:
                    pin = self._pin(endpoint)
                except (KeyError, ValueError):
                    continue
                if "termination" not in pin:
                    continue
                layer, chip = pin["layer"], pin["chip"]
                cuts = unary_union(
                    [
                        r["geometry"]
                        for group in rows.values()
                        for r in group
                        if r["subtract"]
                        and not r["helper"]
                        and r["layer"] == layer
                        and r["chip"] == chip
                    ]
                )
                ground = boundary.difference(cuts)
                end = _signal(rows[record["name"]], layer, chip).intersection(
                    Point(pin["position"]).buffer(pin["width"])
                )
                contact = not end.is_empty and end.distance(ground) <= 2e-9
                if contact != (pin["termination"] == "grounded"):
                    errors.append(f"{endpoint}: physical {pin['termination']} termination failed")
                termination_checks += 1
        return {
            "geometry_passed": not errors,
            "errors": errors,
            "components": len(rows),
            "routes": len(self.routes),
            "component_pairs_checked": pairs,
            "physical_terminations_checked": termination_checks,
            "coupling_intents": len(self.couplings),
            "process_status": self.provider.technology.status,
            "em_status": "not_solved",
            "fabrication_released": False,
            "scope": "Intercomponent geometry and route interfaces; intradevice/ground/process/EM qualification separate",
        }

    def to_design(self):
        """Import an immutable v4 snapshot and record physical nets/coupling intents."""
        report = self.verify()
        if not report["geometry_passed"]:
            raise ValueError("; ".join(report["errors"]))
        design = Design(self.name, chip_size=self.chip_size, pdk=self.provider)
        design.variables.update(copy.deepcopy(dict(self.session.design.variables)))
        design.chips["main"].update(material="unspecified", thickness=None)
        for name, cell in self.cells.items():
            chips = {r["chip"] for r in self._geometry(cell)} | {p["chip"] for p in cell.ports()}
            chips.update(row["chip"] for row in cell.geometry() if row["chip"] != "auxiliary")
            for native_chip in sorted(chips - design.chips.keys()):
                design.add_chip(native_chip, self.chip_size, material="unspecified", thickness=None)
            chip = min(chips, default="main")
            self._import_component(
                design,
                cell,
                name=name,
                chip=chip,
                layer_bindings=self.layer_bindings,
                face_mapping={c: c for c in chips},
                terminal_bindings=self._bindings[name],
            )
            native_links = self._internal_links(cell)
            design.get_component(name).analysis_model["internal_links"] = copy.deepcopy(
                native_links
            )
            for index, link in enumerate(native_links):
                if link["mechanism"] == "capacitive":
                    design.connectivity.add_field_link(
                        f"__native_{name}_{index}",
                        (name, link["left"]),
                        (name, link["right"]),
                        kind="planar_capacitive",
                        metadata={
                            "internal_device_relation": True,
                            "native_model": cell.identifier,
                            "calibrated": False,
                        },
                    )
        # Merge routes only when their pins touch the same physical native
        # conductor (e.g. a tee through line). A capacitor's electrodes remain
        # distinct DC nodes even though they belong to one component.
        groups: list[dict[str, Any]] = []
        for record in self.routes:
            members = {
                record["endpoints"][0],
                (record["name"], "start"),
                (record["name"], "end"),
                record["endpoints"][1],
            }
            touching = []
            for index, group in enumerate(groups):
                connected = False
                for a in members:
                    for b in group["members"]:
                        if a[0] != b[0]:
                            continue
                        pa, pb = self._pin(a), self._pin(b)
                        if pa["layer"] != pb["layer"] or pa["chip"] != pb["chip"]:
                            continue
                        signal = _signal(self._geometry(self.cells[a[0]]), pa["layer"], pa["chip"])
                        pieces = (
                            [signal]
                            if signal.geom_type == "Polygon"
                            else getattr(signal, "geoms", ())
                        )
                        if a == b or any(
                            g.distance(Point(pa["position"])) <= 2e-9
                            and g.distance(Point(pb["position"])) <= 2e-9
                            for g in pieces
                        ):
                            connected = True
                if connected:
                    touching.append(index)
            merged: dict[str, Any] = {"members": members, "records": [record]}
            for index in reversed(touching):
                group = groups.pop(index)
                merged["members"].update(group["members"])
                merged["records"].extend(group["records"])
            groups.append(merged)
        for group in groups:
            record = group["records"][0]
            chip = self._pin(record["endpoints"][0])["chip"]
            design.add_net(
                record["name"],
                record["role"],
                sorted(group["members"]),
                chip=chip,
                metadata={
                    "routes": [r["name"] for r in group["records"]],
                    "dc_grouping": "native_conductor_geometry",
                },
            )
        for coupling in self.couplings:
            endpoints = []
            for side in ("left", "right"):
                component, region = coupling[side]
                geometry = unary_union(
                    [
                        r["geometry"]
                        for r in self._geometry(self.cells[component])
                        if r["name"] == region and not r["helper"] and not r["subtract"]
                    ]
                )
                terminal = f"__coupling_{coupling['name']}_{side}"
                design.get_component(component).add_terminal(
                    terminal,
                    tuple(geometry.representative_point().coords)[0],
                    0,
                    interface="field",
                    role="coupling",
                )
                endpoints.append((component, terminal))
            design.connectivity.add_field_link(
                coupling["name"],
                *endpoints,
                kind="planar_" + coupling["mechanism"],
                metadata=copy.deepcopy(coupling),
            )
        design.metadata[self._metadata_key] = {
            "verification": report,
            "coupling_intents": copy.deepcopy(self.couplings),
            "provider": self.provider.provenance(),
        }
        return design

    def write(self, directory):
        """Export verified review GDS/OAS with PDK layer mapping and a JSON manifest."""
        import json

        report = self.verify()
        self.to_design()
        output = Path(directory)
        output.mkdir(parents=True, exist_ok=True)
        report["readback"] = [
            self._write_geometry(output / f"layout.{suffix}") for suffix in ("gds", "oas")
        ]
        report["couplings"] = copy.deepcopy(self.couplings)
        report["layer_mapping"] = {
            key: {
                "semantic": semantic,
                "layer": self.provider.technology.layers[semantic].layer,
                "process_datatype": self.provider.technology.layers[semantic].datatype,
                "polarity": self.provider.technology.layers[semantic].polarity,
            }
            for key, semantic in self.layer_bindings.items()
        }
        report["review_datatype_encoding"] = (
            "4 * process_datatype + kind: conductor=0, subtraction=1, helper=2, junction_model=3"
        )
        (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
