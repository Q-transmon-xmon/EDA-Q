"""Resolve a KQCircuits project topology against the selected native PCells."""

import math

import networkx as nx

from edaq.core.connectivity import Endpoint
from edaq.interfaces import ConnectionPlan, PortBinding

from ._constrained_routing import _LayoutPreflightError
from .kqcircuits_composition import KQLayout


def _failure(node, code, message, **details):
    issue = {"code": code, "component": node, "message": message, **details}
    return _LayoutPreflightError({"passed": False, "issues": [issue]}, message)


def _device_specs(graph, spec):
    devices = {}
    for node in graph.nodes:
        override = spec.get("devices", {}).get(node, {})
        if isinstance(override, str):
            override = {"identifier": override}
        if not isinstance(override, dict) or override.keys() - {
            "identifier",
            "options",
            "role",
            "terminal_bindings",
        }:
            raise ValueError(f"{node}: expected identifier, options, role or terminal_bindings")
        item = dict(override)
        if "model" in spec:
            item.setdefault("identifier", spec["model"])
            item.setdefault("role", spec.get("role", "resonator"))
        if not item.get("identifier"):
            raise ValueError(f"{node}: specify a native identifier or a project model")
        devices[node] = item
    return devices


def _edge_overrides(graph, rows):
    edges = {frozenset(edge) for edge in graph.edges}
    reserved = {}
    for (left, a), (right, b) in rows:
        edge = frozenset((left, right))
        if edge not in edges or edge in reserved:
            raise ValueError(f"Unknown or repeated KQCircuits edge_ports override {left}/{right}")
        if any(pin is not None and (not isinstance(pin, str) or not pin) for pin in (a, b)):
            raise ValueError(f"{left}/{right}: pin names must be nonempty strings or null")
        reserved[edge] = {left: a, right: b}
    return reserved


def _eligible_ports(layout, node, item, fixed, role, terminations):
    # Measure the native references at zero rotation. Explicit placement angles
    # must stay fixed, including an explicit zero.
    options = dict(item.get("options", {}))
    angle = options.pop("orientation", None)
    probe = layout.add(
        item["identifier"],
        node,
        options=options,
        role=item.get("role"),
        terminal_bindings=item.get("terminal_bindings"),
    )
    profile = layout.provider.technology.profile(role)
    explicit = {p for p in fixed if p is not None}
    if len(explicit) != sum(p is not None for p in fixed):
        raise _failure(node, "port_capacity", f"{node}: edge_ports reuses a native pin")
    directions = {}
    candidates = []
    electrical = [p for p in probe.ports() if p["interface"] == "electrical"]
    for port in electrical:
        pin = port["name"]
        binding = item.get("terminal_bindings", {}).get(pin, {})
        compatible_role = role in (binding.get("role"), *binding.get("capabilities", ()))
        if binding.get("role") and not compatible_role:
            continue
        if terminations.get((node, pin), "required") != "required":
            continue
        if abs(port["width"] - profile.width) > 1e-9 or abs(port["gap"] - profile.gap) > 1e-9:
            continue
        # Swissmon has a separate flux line. Only its coupler electrodes serve
        # as default resonator contacts. Other multiport devices need bindings.
        swissmon = item["identifier"] == "kqc.qubits.Swissmon"
        automatic = (
            compatible_role
            or len(electrical) == 1
            or (swissmon and role == "resonator" and pin in {"cplr0", "cplr1", "cplr2"})
        )
        if not automatic and pin not in explicit:
            continue
        try:
            layout._pin((node, pin))  # Verify conductor contact and an unambiguous metal layer.
        except ValueError:
            continue
        directions[pin] = port["direction"]
        if automatic and pin not in explicit:
            candidates.append(pin)
    missing = explicit - directions.keys()
    if missing:
        raise _failure(
            node, "incompatible_port", f"{node}: incompatible native pin {sorted(missing)}"
        )
    return directions, candidates, angle


def _choose_ports(layout, graph, node, item, neighbors, fixed, role, terminations):
    """Match each incident edge to a distinct electrode by its native outward normal."""
    directions, candidates, angle = _eligible_ports(layout, node, item, fixed, role, terminations)
    holes = [i for i, pin in enumerate(fixed) if pin is None]
    if len(candidates) < len(holes):
        raise _failure(
            node,
            "port_capacity",
            f"{node}: {len(holes)} free endpoints needed, compatible pins {candidates}. "
            "Check the native model, cross-section and terminal role bindings.",
            compatible_pins=candidates,
        )
    required = {p for (n, p), policy in terminations.items() if n == node and policy == "required"}
    x, y = graph.positions[node]
    bearings = [
        math.degrees(math.atan2(graph.positions[n][1] - y, graph.positions[n][0] - x))
        for n in neighbors
    ]
    # Prefer the native axes, then flip both axes, before exchanging X and Y.
    # This keeps adjacent grid devices on a common routing axis.
    angles = (float(angle),) if angle is not None else (0, 180, 90, 270)
    # Integer weights keep ties reproducible. Covering a required pin outranks
    # any possible improvement in the angular deviation summed over this node.
    required_bonus = 180_000_000 * len(neighbors) + 1
    best_score = None
    for rank, rotation in enumerate(angles):
        choices = nx.Graph()
        for index, bearing in enumerate(bearings):
            for pin in candidates if fixed[index] is None else (fixed[index],):
                deviation = abs(math.remainder(directions[pin] + rotation - bearing, 360))
                weight = (required_bonus if pin in required else 0) - round(1e6 * deviation)
                choices.add_edge(index, pin, weight=weight)
        assignment, weight = _matching(choices)
        if len(assignment) != len(neighbors) or required - set(assignment.values()):
            continue
        score = (-weight, rank)
        if best_score is None or score < best_score:
            best_score = score
            best_graph, best_assignment, best_rotation = choices, assignment, rotation
    if best_score is None:
        raise _failure(node, "termination", f"{node}: required pins cannot cover these edges")
    # Removing each selected free edge detects a second optimum without relying
    # on the graph library's ordering of equally weighted matches.
    for index in holes:
        pin = best_assignment[index]
        saved = best_graph[index][pin]["weight"]
        best_graph.remove_edge(index, pin)
        alternative, weight = _matching(best_graph)
        if len(alternative) == len(neighbors) and weight == -best_score[0]:
            raise _failure(
                node,
                "ambiguous_port",
                f"{node}: multiple native pin assignments fit equally. Specify edge_ports.",
                neighbors=neighbors,
                compatible_pins=candidates,
            )
        best_graph.add_edge(index, pin, weight=saved)
    return best_rotation, [best_assignment[i] for i in range(len(neighbors))]


def _matching(choices):
    pairs = nx.max_weight_matching(choices, maxcardinality=True)
    # Edge indices are integers and native pin names are strings.
    assignment = {}
    for a, b in pairs:
        index, pin = (a, b) if isinstance(a, int) else (b, a)
        assignment[index] = pin
    return assignment, sum(choices[a][b]["weight"] for a, b in pairs)


def _resolve_topology(layout, graph, spec, terminations):
    role = spec.get("role", "resonator")
    devices = _device_specs(graph, spec)
    ports = _edge_overrides(graph, spec.get("edge_ports", ()))
    explicit = len(ports) == len(graph.edges) and all(
        pin is not None for ends in ports.values() for pin in ends.values()
    )
    if "model" in spec or not explicit:
        # The probe assembly and the placed assembly have independent native sessions.
        probe = KQLayout(layout.provider, name=layout.name, chip_size=layout.chip_size)
        neighbors: dict[str, list[str]] = {node: [] for node in graph.nodes}
        for a, b in graph.edges:
            neighbors[a].append(b)
            neighbors[b].append(a)
        for node, adjacent in neighbors.items():
            if not adjacent:
                continue
            edges = [ports.setdefault(frozenset((node, n)), {}) for n in adjacent]
            angle, pins = _choose_ports(
                probe,
                graph,
                node,
                devices[node],
                adjacent,
                [ends.get(node) for ends in edges],
                role,
                terminations,
            )
            item = devices[node]
            item["options"] = {**item.get("options", {}), "orientation": angle}
            for ends, pin in zip(edges, pins, strict=True):
                ends[node] = pin
    plans = []
    for i, (left, right) in enumerate(graph.edges):
        ends = ports[frozenset((left, right))]
        plans.append(
            ConnectionPlan(
                f"R{i:03d}",
                PortBinding(Endpoint(left, ends[left]), role, "electrical"),
                PortBinding(Endpoint(right, ends[right]), role, "electrical"),
                route_model=layout._route_model,
                mechanism="electrical",
            )
        )
    return devices, plans
