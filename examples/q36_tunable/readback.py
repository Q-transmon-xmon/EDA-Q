# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Direct pad-to-tip extraction, including individually isolated ground-return branches."""

import json

import klayout.db as k

from edaq.pdk.qfoundry import box

from .export import read_layer
from .layout import floor


def check(masks, netlist):
    file = masks / "qf36_tqtc_carrier.gds"
    metal = (floor(24000) - read_layer(file, (1, 0), mirror=True)).merged()
    bridge = read_layer(file, (22, 2), mirror=True)
    nets = json.loads(netlist.read_text())["carrier_nets"]
    cuts = k.Region()
    for n in nets:
        if n["role"].endswith("flux"):
            x, y = n["centerline_um"][-1]
            cuts += box(x - 10, y - 18, x + 10, y - 16)
    opened = (metal - cuts).merged()
    ground = opened.interacting(box(-11999, -11999, -11990, -11990))
    intact_ground = metal.interacting(box(-11999, -11999, -11990, -11990))
    results = []
    for n in nets:
        if not n["ports"]:
            continue
        x, y = n["ports"][0]
        pad = box(x - 5, y - 5, x + 5, y + 5)
        signal = opened.interacting(pad)
        if n["role"] == "feedline":
            x, y = n["ports"][1]
        else:
            x, y = n["centerline_um"][-1]
            if n["role"].endswith("flux"):
                y -= 26
        tip = box(x - 1, y - 1, x + 1, y + 1)
        passes = signal.count() == 1 and (tip - signal).is_empty() and (signal & ground).is_empty()
        if n["role"].endswith("flux"):
            # intact layout must ground the pad; removing only the terminal shorts isolates it.
            passes &= (pad - intact_ground).is_empty()
        results.append(
            dict(
                net=n["id"],
                role=n["role"],
                passed=passes,
                bridge_only_path=(
                    not (bridge & pad).is_empty() and (tip - bridge.interacting(pad)).is_empty()
                ),
            )
        )
    return results
