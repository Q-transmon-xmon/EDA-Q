# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Dimensions and physical net records for the two-die study."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import klayout.db as kdb

    from .devices import Device


@dataclass(frozen=True)
class Parameters:
    """Explicit geometry assumptions; all lengths are in micrometers."""

    pitch: float = 3000.0
    qubit_die: float = 20000.0
    carrier_die: float = 24000.0
    pad_x: float = 11500.0
    pad_pitch: float = 300.0
    lane_pitch: float = 80.0
    min_width: float = 3.0
    min_space: float = 6.0
    bump_diameter: float = 30.0
    ubm_diameter: float = 50.0
    bump_clearance: float = 80.0
    bump_min_center_spacing: float = 250.0
    bend_radius: float = 50.0
    tunnel_bridge_width: float = 8.0
    bridge_contact_size: float = 10.2
    bridge_contact_inner_edge: float = 18.0
    bridge_metal_enclosure: float = 1.1
    chip_gap: float = 10.0
    qubit_island_width: float = 420.0
    qubit_island_height: float = 200.0
    drive_terminal_y: float = -140.0
    readout_terminal_y: float = 160.0
    effective_permittivity: float = 6.345
    readout_core_width: float = 15.5
    # Optional four-group dimensions, ordered by row/column parity.
    qubit_group_heights: tuple[float, ...] = ()
    qubit_group_junction_widths: tuple[float, ...] = ()
    qubit_group_junction_areas: tuple[float, ...] = ()
    coupler_island_width: float = 280.0
    coupler_island_height: float = 100.0
    coupler_vertical_height: float = 100.0
    coupler_arm_width: float = 15.0
    coupler_vertical_arm_width: float = 15.0
    coupler_horizontal_tip_height: float = 80.0
    coupler_vertical_tip_width: float = 100.0
    coupler_tip_depth: float = 30.0
    coupler_arm_y: float = 70.0
    coupling_gap: float = 12.0
    coupler_junction_width: float = 0.30

    def __post_init__(self):
        """Reject partial parity tables and incompatible physical dimensions."""
        for values in (
            self.qubit_group_heights,
            self.qubit_group_junction_widths,
            self.qubit_group_junction_areas,
        ):
            if values and (len(values) != 4 or min(values) <= 0):
                raise ValueError("A supplied qubit parity table must contain four positive values")
        if self.qubit_group_junction_areas:
            if not self.qubit_group_junction_widths:
                raise ValueError("Explicit junction areas require the corresponding drawn widths")
            for width, area in zip(
                self.qubit_group_junction_widths, self.qubit_group_junction_areas, strict=False
            ):
                if abs(area - width**2) > 2 * 0.001 * width + 0.001**2:
                    raise ValueError(
                        "Junction area differs from the drawn width beyond mask quantization"
                    )
        if not all(
            0.2 <= w <= 0.3
            for w in (*self.qubit_group_junction_widths, self.coupler_junction_width)
        ):
            raise ValueError("Drawn junction widths must remain inside the 200-300 nm PDK interval")

    def junction_area(self, row: int, column: int) -> float:
        """Return the manufacturing target area, including known grid projection."""
        if self.qubit_group_junction_areas:
            return self.qubit_group_junction_areas[(row % 2) * 2 + column % 2]
        return self.junction_width(row, column) ** 2

    def height(self, row: int, column: int) -> float:
        """Return the actual capacitor height at a lattice site."""
        return (
            self.qubit_group_heights[(row % 2) * 2 + column % 2]
            if self.qubit_group_heights
            else self.qubit_island_height
        )

    def junction_width(self, row: int, column: int) -> float:
        """Return the drawn junction width, quantized to the mask grid."""
        return (
            self.qubit_group_junction_widths[(row % 2) * 2 + column % 2]
            if self.qubit_group_junction_widths
            else 0.25
        )


@dataclass
class Net:
    """A physical carrier conductor, its CPW envelope, and package ports."""

    name: str
    role: str
    core: kdb.Region
    envelope: kdb.Region
    points: list[tuple[float, float]]
    ports: list[tuple[float, float]]
    target: str
    radius: float
    length: float
    target_length: float | None = None
    physical_layer: str = "base_metal"


@dataclass
class Study:
    """Device and carrier geometry in assembly coordinates."""

    parameters: Parameters
    devices: list[Device]
    nets: list[Net]
    qubit_gap: kdb.Region
    carrier_gap: kdb.Region
    qubit_ground: kdb.Region
    carrier_ground: kdb.Region
    bumps: list[tuple[float, float]] = field(default_factory=list)

    @property
    def qubits(self) -> list[Device]:
        """All tunable qubits."""
        return [device for device in self.devices if device.role == "qubit"]

    @property
    def couplers(self) -> list[Device]:
        """All tunable coupling oscillators."""
        return [device for device in self.devices if device.role == "coupler"]
