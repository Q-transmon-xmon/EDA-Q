"""Shared physical terminal selection and allocation rules."""

import math

from edaq.core.connectivity import Endpoint


def angle_error(a, b):
    return abs((a - b + 180) % 360 - 180)


def select_terminal(component, capability, interface=None):
    matches = [t for t in component.terminals.values() if t.supports(capability, interface)]
    if len(matches) != 1:
        raise ValueError(
            f"{component.name}: expected one {capability!r}/{interface} terminal, "
            f"found {[t.name for t in matches]}; supply a component adapter"
        )
    return matches[0]


def resolve_couplings(design, topology):
    """Allocate all edges together, respecting terminal capacity and facing directions.

    A constrained backtracking assignment avoids order-dependent greedy choices.
    Components with multiple same-side ports can use explicit terminal hints.
    """
    choices = []
    for edge in topology.couplings:
        left, right = (design.get_component(n) for n in (edge.left, edge.right))
        bearing = math.degrees(math.atan2(right.pos_y - left.pos_y, right.pos_x - left.pos_x))
        banks = []
        for comp, hint, angle in (
            (left, edge.left_terminal, bearing),
            (right, edge.right_terminal, bearing + 180),
        ):
            candidates = [
                t
                for t in comp.terminals.values()
                if t.supports("coupling", "capacitive")
                and (hint is None or t.name == hint)
                and angle_error(t.direction, angle) <= 45
            ]
            banks.append(candidates)
        pairs = [
            (a, b)
            for a in banks[0]
            for b in banks[1]
            if angle_error(a.direction, b.direction + 180) < 1e-6
        ]
        pairs.sort(
            key=lambda pair: (
                angle_error(pair[0].direction, bearing),
                math.dist(pair[0].position, pair[1].position),
                pair[0].name,
                pair[1].name,
            )
        )
        if not pairs:
            raise ValueError(
                f"{edge.name}: no compatible facing capacitive terminals on "
                f"{edge.left}/{edge.right}"
            )
        choices.append((edge, pairs))
    choices.sort(key=lambda item: (len(item[1]), item[0].name))
    usage: dict[tuple[str, str], int] = {}
    result: dict[str, tuple[object, object]] = {}

    def assign(index):
        if index == len(choices):
            return True
        edge, pairs = choices[index]
        for pair in pairs:
            keys = [(t.component, t.name) for t in pair]
            if any(usage.get(k, 0) >= t.max_connections for k, t in zip(keys, pair, strict=False)):
                continue
            for k in keys:
                usage[k] = usage.get(k, 0) + 1
            result[edge.name] = pair
            if assign(index + 1):
                return True
            for k in keys:
                usage[k] -= 1
        return False

    if not assign(0):
        raise ValueError(
            "Topology exceeds compatible terminal capacity; add ports or change placement"
        )
    return result


def terminal_states(design):
    used: dict[Endpoint, int] = {}
    for link in [
        *design.connectivity.capacitive_links.values(),
        *design.connectivity.field_links.values(),
    ]:
        for ep in (link.left, link.right):
            used[ep] = used.get(ep, 0) + 1
    states = {}
    for item in design.components.values():
        for terminal in item.terminals.values():
            if not terminal.supports("coupling"):
                continue
            ep = Endpoint(item.name, terminal.name)
            count = used.get(ep, 0)
            if count > terminal.max_connections:
                raise ValueError(f"Terminal capacity exceeded: {ep}")
            if not count and terminal.unused == "required":
                raise ValueError(f"Required terminal is unconnected: {ep}")
            if not count and terminal.unused not in {
                "sealed",
                "open",
                "grounded",
                "internal",
                "external",
            }:
                raise ValueError(f"No termination policy: {ep}")
            states[f"{item.name}.{terminal.name}"] = "connected" if count else terminal.unused
    return states
