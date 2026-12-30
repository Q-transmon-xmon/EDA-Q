# Placement/routing policy adapted from scpd tqtc (MIT, TUM/MQSC 2026).
"""Native EDA-Q assembly of the current QF36 tunable-qubit/coupler design.

Runtime dependencies stop at the supplied PDK. scpd is used only by the
independent comparison command in tools/verify_qf36_reference.py.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from edaq.core.design import Design
from edaq.elements.couplers.qf36_coupler import QF36Coupler
from edaq.elements.qf36_geometry import rounded_path_length
from edaq.elements.qubits.qf36_qubit import QF36Qubit
from edaq.elements.transmission_lines.qf36_route import QF36Route
from edaq.pdk.qfoundry import cpw_parameters, pdk_root


@dataclass(frozen=True)
class QF36Parameters:
    pitch_um: float = 3000.0
    qubit_die_um: float = 20000.0
    carrier_die_um: float = 24000.0
    pad_x_um: float = 11500.0
    lane_pitch_um: float = 55.0
    pad_pitch_um: float = 200.0
    min_width_um: float = 3.0
    min_space_um: float = 6.0
    bump_diameter_um: float = 30.0
    ubm_diameter_um: float = 50.0
    bump_clearance_um: float = 80.0
    chip_gap_um: float = 10.0
    pdk_path: str = ""


def half_wave_length_um(freq_ghz, eps_eff=6.345):
    return 299792458.0 / (2 * freq_ghz * 1e9 * math.sqrt(eps_eff)) * 1e6


def _resonator_points(x, y, span, inlet=None):
    left, right = x - span / 2, x + span / 2
    points = [inlet or (x - 130, y + 160), (left, y + 160), (left, y + 320)]
    for index in range(8):
        endpoint = right if index % 2 == 0 else left
        points.append((endpoint, y + 320 + 80 * index))
        if index < 7:
            points.append((endpoint, y + 400 + 80 * index))
    points.extend([(left, y + 1064.5), (left + 250, y + 1064.5)])
    return points


def _add_route(design, name, role, points, ports, target="", radius=50, target_length=None):
    flux = role in {"qubit_flux", "coupler_flux"}
    dims = cpw_parameters(design.metadata["qfoundry_pdk"])[
        "flux_line" if flux else "resonator" if role == "resonator" else "feedline"
    ]
    route = design.add_component(
        QF36Route,
        name,
        chip="carrier",
        role=role,
        target=target,
        points=[[x * 1e-6, y * 1e-6] for x, y in points],
        package_ports=[[x * 1e-6, y * 1e-6] for x, y in ports],
        width=dims["width"] * 1e-6,
        gap=dims["gap"] * 1e-6,
        radius=radius * 1e-6,
    )
    metadata = {
        "target": target,
        "raw_centerline_um": points,
        "centerline_um": [(x * 1e6, y * 1e6) for x, y in route.centerline_points],
        "radius_um": radius,
        "length_um": route.get_length() * 1e6,
        "unloaded_target_length_um": target_length,
        "physical_layer": "carrier base metal",
        "grounded_end": flux,
    }
    endpoints = [(name, "start"), (name, "end")]
    endpoints += [(name, f"package_{i}") for i in range(len(ports))]
    design.add_net(name, role, endpoints, chip="carrier", metadata=metadata)
    if target:
        terminal = "flux" if flux else "readout" if role == "resonator" else "drive"
        design.connectivity.add_field_link(
            name + "_interface",
            (name, "start" if role == "resonator" else "end"),
            (target, terminal),
            kind="inductive_projection" if flux else "capacitive_projection",
        )
    return route


def _add_controls(design, targets, row_y, side, p, vertical_band=False):
    # Closest targets take the shallowest lanes; keep both banks monotonic.
    targets = sorted(targets, key=lambda item: -side * item[0])
    for index, (tx, ty, name, role, target) in enumerate(targets):
        lane_y = row_y - (200 if vertical_band else 350) - index * p.lane_pitch_um
        pad_y = row_y + (500 if vertical_band else 800) - index * p.pad_pitch_um
        pad = (side * p.pad_x_um, pad_y)
        points = [
            (side * (p.pad_x_um - 340), pad_y),
            (side * 10750, pad_y),
            (side * 9000, lane_y),
            (tx, lane_y),
            (tx, ty),
        ]
        _add_route(design, name, role, points, [pad], target)


def _target_um(component, terminal):
    """Consume the component interface on the physical 1 nm grid."""
    return tuple(round(value * 1e6, 3) for value in component.get_terminal(terminal).position)


def _control_target(component, terminal, suffix, role):
    return (*_target_um(component, terminal), component.name + suffix, role, component.name)


def build_qf36(parameters=None):
    p = parameters or QF36Parameters()
    design = Design(
        "QF36_TQTC",
        chip_size=(p.qubit_die_um * 1e-6,) * 2,
        metadata={
            "reference": "designs/qf36/tqtc",
            "qfoundry_pdk": str(pdk_root(p.pdk_path)),
            "qf36_parameters": asdict(p),
            "status": "engineering_review",
            "fabrication_released": False,
            "assembly_units": "m",
            "carrier_mirror_x": True,
            "assembly_coordinate_system": "common assembly; mirror carrier only at export",
        },
    )
    design.add_chip("quantum", (p.qubit_die_um * 1e-6,) * 2, thickness=500e-6)
    design.add_chip("carrier", (p.carrier_die_um * 1e-6,) * 2, thickness=500e-6)
    for row in range(6):
        for col in range(6):
            x, y = (col - 2.5) * p.pitch_um, (row - 2.5) * p.pitch_um
            qname = f"Q{row * 6 + col:02d}"
            common = dict(chip="quantum", pdk_path=design.metadata["qfoundry_pdk"])
            design.add_component(QF36Qubit, qname, pos_x=x * 1e-6, pos_y=y * 1e-6, **common)
            for valid, name, dx, dy, orientation, neighbor in [
                (
                    col < 5,
                    f"CH{row}{col}",
                    p.pitch_um / 2,
                    0,
                    "horizontal",
                    f"Q{row * 6 + col + 1:02d}",
                ),
                (
                    row < 5,
                    f"CV{row}{col}",
                    0,
                    p.pitch_um / 2,
                    "vertical",
                    f"Q{(row + 1) * 6 + col:02d}",
                ),
            ]:
                if valid:
                    coupler = design.add_component(
                        QF36Coupler,
                        name,
                        pos_x=(x + dx) * 1e-6,
                        pos_y=(y + dy) * 1e-6,
                        orientation=orientation,
                        pitch=p.pitch_um * 1e-6,
                        **common,
                    )
                    coupler.metadata["neighbors"] = [qname, neighbor]
    devices = list(design.components.values())
    for item in devices:
        if not isinstance(item, QF36Coupler):
            continue
        first, second = cast(list[str], item.metadata["neighbors"])
        terminals = (
            ("coupler_E", "coupler_W")
            if item.orientation == "horizontal"
            else ("coupler_N", "coupler_S")
        )
        for label, neighbor, terminal in zip(("A", "B"), (first, second), terminals, strict=False):
            design.add_capacitive_link(
                item.name + "_" + label,
                (item.name, "qubit_" + label),
                (neighbor, terminal),
                gap=12e-6,
            )
    for row in range(6):
        y = (row - 2.5) * p.pitch_um
        for side in (-1, 1):
            targets = []
            for item in devices:
                x, iy = item.pos_x * 1e6, item.pos_y * 1e6
                if abs(iy - y) > 1e-6:
                    continue
                if isinstance(item, QF36Qubit) and (x < 0) == (side < 0):
                    targets.extend(
                        [
                            _control_target(item, "drive", "_XY", "drive"),
                            _control_target(item, "flux", "_Z", "qubit_flux"),
                        ]
                    )
                if isinstance(item, QF36Coupler) and item.orientation == "horizontal":
                    bank = (-1 if row % 2 == 0 else 1) if abs(x) < 1e-6 else (-1 if x < 0 else 1)
                    if bank == side:
                        targets.append(_control_target(item, "flux", "_Z", "coupler_flux"))
            _add_controls(design, targets, y, side, p)
            if row < 5:
                targets = [
                    _control_target(item, "flux", "_Z", "coupler_flux")
                    for item in devices
                    if isinstance(item, QF36Coupler)
                    and item.orientation == "vertical"
                    and abs(item.pos_y * 1e6 - y - p.pitch_um / 2) < 1e-6
                    and (item.pos_x < 0) == (side < 0)
                ]
                _add_controls(design, targets, y + p.pitch_um / 2, side, p, True)
        feed_y = y + 1100
        feed = _add_route(
            design,
            f"RO{row}",
            "feedline",
            [(-p.pad_x_um + 340, feed_y), (p.pad_x_um - 340, feed_y)],
            [(-p.pad_x_um, feed_y), (p.pad_x_um, feed_y)],
        )
        for col in range(6):
            x = (col - 2.5) * p.pitch_um
            qname = f"Q{row * 6 + col:02d}"
            inlet = _target_um(design.get_component(qname), "readout")
            target = half_wave_length_um(6.1 + 0.12 * col)
            low, high = 700.0, 1400.0
            for _ in range(32):
                mid = (low + high) / 2
                if rounded_path_length(_resonator_points(x, y, mid, inlet), 25) < target:
                    low = mid
                else:
                    high = mid
            resonator = _add_route(
                design,
                qname + "_R",
                "resonator",
                _resonator_points(x, y, (low + high) / 2, inlet),
                [],
                qname,
                25,
                target,
            )
            tap = f"tap_{col}"
            feed.add_terminal(
                tap,
                (resonator.centerline_points[-1][0], feed_y * 1e-6),
                270,
                node=feed.name,
                role="resonator_tap",
                chip="carrier",
                interface="capacitive",
            )
            design.connectivity.add_field_link(
                qname + "_bus",
                (resonator.name, "end"),
                (feed.name, tap),
                kind="planar_capacitive",
                metadata={"gap_um": 20},
            )
    errors = design.connectivity.validate()
    if errors:
        raise ValueError("QF36 topology: " + "; ".join(errors))
    design.metadata["qf36_budget"] = {
        "qubits": 36,
        "couplers": 60,
        "carrier_nets": 174,
        "capacitive_interfaces": 120,
        "package_ports": 144,
    }
    design.metadata["junction_budget"] = {"junctions": 192, "patches": 384, "islands": 192}
    return design


def export_qf36(design, output_dir: str | Path, *, backend="klayout"):
    from edaq.qf36_masks import export_masks

    if backend != "klayout":
        raise ValueError('QF36 resolved negative masks require backend="klayout"')
    if design.metadata.get("compiled"):
        from edaq.export import export_compiled

        return export_compiled(design, output_dir)
    return export_masks(design, Path(output_dir))


def build_qf36_variant(
    variant="tunable",
    *,
    pdk=None,
    library=None,
    topology=None,
    placement=None,
    routing=None,
    validate=True,
):
    """Compile a 36-qubit preset through the extensible topology pipeline.

    ``fixed`` reproduces scpd v1 (tunable qubits, floating fixed capacitive links).
    ``tunable`` selects the two-island qubit and independent SQUID coupler models.
    Call build_layout directly for other topology sizes and placement policies.
    """
    from edaq.layout import RoutingPolicy, build_layout
    from edaq.packaging import GroundBumpPolicy
    from edaq.pdk.providers import QFoundryProvider
    from edaq.topology import rectangular_topology

    if variant not in {"fixed", "tunable"}:
        raise ValueError("QF36 variant must be 'fixed' or 'tunable'")
    fixed = variant == "fixed"
    default_topology, default_placement = rectangular_topology(
        qubit="qfoundry.fixed_qubit" if fixed else "qfoundry.squid",
        coupler="floating_bridge" if fixed else "squid_bridge",
        pitch=1450e-6 if fixed else 3000e-6,
    )
    if (topology is None) != (placement is None):
        raise ValueError("Custom topology and placement must be supplied together")
    return build_layout(
        topology or default_topology,
        placement or default_placement,
        pdk=pdk or QFoundryProvider(),
        library=library,
        routing=routing
        or (
            RoutingPolicy(
                layout="fixed_v1",
                pad_pitch=165e-6,
                package_x=6900e-6,
                qubit_die=10e-3,
                carrier_die=15e-3,
            )
            if fixed
            else RoutingPolicy()
        ),
        name="QF36_FIXED" if fixed else "QF36_COMPILED_TUNABLE",
        validate=validate,
        packaging=GroundBumpPolicy() if fixed else None,
    )
