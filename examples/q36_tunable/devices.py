# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Floating two-island SQUID devices made with QFoundry primitives."""

from __future__ import annotations

from dataclasses import dataclass

import klayout.db as kdb

from edaq.pdk.qfoundry import DBU, Junction, box, capacitor_islands, junction_template, move


@dataclass
class Device:
    """One floating oscillator with two isolated base-metal terminals."""

    name: str
    role: str
    x: float
    y: float
    islands: tuple[kdb.Region, kdb.Region]
    envelope: kdb.Region
    junctions: list[Junction]
    neighbors: tuple[str, ...] = ()
    orientation: str = ""

    @property
    def metal(self) -> kdb.Region:
        """The union of the two base-metal islands."""
        return (self.islands[0] + self.islands[1]).merged()


def device(
    name: str,
    role: str,
    x: float,
    y: float,
    neighbors: tuple[str, ...] = (),
    orientation: str = "",
    pitch: float = 3000.0,
    island_width: float | None = None,
    island_height: float | None = None,
    qubit_width: float = 420.0,
    qubit_height: float = 200.0,
    upper_qubit_height: float | None = None,
    junction_width: float | None = None,
    arm_width: float = 15.0,
    arm_y: float = 70.0,
    tip_height: float = 80.0,
    tip_width: float = 100.0,
    tip_depth: float = 30.0,
    coupling_gap: float = 12.0,
) -> Device:
    """Build a shunted SQUID with separate capacitive arms for each neighbor.

    Horizontal buses couple their upper island to the left qubit and their
    lower island to the right qubit. Vertical buses use the upper and lower
    neighbors. All junctions retain the same evaporation orientation.

    Returns:
        A device with a complete insulating moat and PDK contact cuts.
    """
    jj = junction_template(
        junction_width if junction_width is not None else 0.25 if role == "qubit" else 0.30
    )
    width, height = (420.0, 200.0) if role == "qubit" else (280.0, 100.0)
    width = island_width if island_width is not None else width
    height = island_height if island_height is not None else height
    upper, lower = (region.dup() for region in capacitor_islands(width, height, 40.0))
    if orientation == "horizontal":
        # Twelve micrometers separate each arm tip from its qubit island.
        end = pitch / 2 - qubit_width / 2 - coupling_gap
        upper += box(-end, arm_y - arm_width / 2, -width / 2 + 20, arm_y + arm_width / 2)
        upper += box(-end, arm_y - tip_height / 2, -end + tip_depth, arm_y + tip_height / 2)
        lower += box(width / 2 - 20, -arm_y - arm_width / 2, end, -arm_y + arm_width / 2)
        lower += box(end - tip_depth, -arm_y - tip_height / 2, end, -arm_y + tip_height / 2)
    elif orientation == "vertical":
        top_height = upper_qubit_height if upper_qubit_height is not None else qubit_height
        top_end = pitch / 2 - top_height - 20.0 - coupling_gap
        bottom_end = pitch / 2 - qubit_height - 20.0 - coupling_gap
        upper += box(-arm_width / 2, 20 + height / 2, arm_width / 2, top_end)
        upper += box(-tip_width / 2, top_end - tip_depth, tip_width / 2, top_end)
        lower += box(-arm_width / 2, -bottom_end, arm_width / 2, -20 - height / 2)
        lower += box(-tip_width / 2, -bottom_end, tip_width / 2, -bottom_end + tip_depth)
    cuts, junctions = kdb.Region(), []
    for offset in (-20.0, 20.0):
        cuts += move(jj.cut, offset, 0)
        junctions.append(
            Junction(
                move(jj.metal, x + offset, y),
                move(jj.cut, x + offset, y),
                move(jj.patch.sized(round(2.0 / DBU)), x + offset, y),
                tuple(move(electrode, x + offset, y) for electrode in jj.electrodes),
                move(jj.overlap, x + offset, y),
            )
        )
    raw = (upper + lower).merged()
    envelope = raw.sized(30000) + box(-width / 2 - 30, -height - 50, width / 2 + 30, height + 50)
    return Device(
        name,
        role,
        x,
        y,
        (move((upper - cuts).merged(), x, y), move((lower - cuts).merged(), x, y)),
        move(envelope.merged(), x, y),
        junctions,
        neighbors,
        orientation,
    )
