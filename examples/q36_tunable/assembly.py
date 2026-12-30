# Copyright (c) 2026 Chair for Design Automation, TUM
# Copyright (c) 2026 Munich Quantum Software Company GmbH
# All rights reserved.
# SPDX-License-Identifier: MIT

"""Combine the two delivered die masks in face-to-face assembly coordinates."""

from collections import Counter
from pathlib import Path

import klayout.db as kdb

CARRIER_MIRROR = kdb.Trans(kdb.Trans.M90)
CARRIER_LAYERS = {(1, 0): (10, 0), (100, 0): (110, 0)}
TOP = "QF36_FLIP_CHIP_ASSEMBLY"


def read_layout(path: Path) -> kdb.Layout:
    layout = kdb.Layout()
    layout.read(str(path))
    if len(layout.top_cells()) != 1:
        raise ValueError(f"Expected one top cell in {path.name}")
    return layout


def layer_map(layout: kdb.Layout) -> dict[tuple[int, int], int]:
    return {(info.layer, info.datatype): layout.find_layer(info) for info in layout.layer_infos()}


def geometry(cell: kdb.Cell, layer: int) -> kdb.Region:
    return kdb.Region(cell.begin_shapes_rec(layer)).merged()


def labels(cell: kdb.Cell, layer: int, transform: kdb.Trans) -> Counter:
    result = Counter()
    shapes = cell.begin_shapes_rec(layer)
    while not shapes.at_end():
        shape = shapes.shape()
        if shape.is_text():
            label = shape.text.transformed(shapes.trans()).transformed(transform)
            result[label.string, label.x, label.y, label.trans.rot] += 1
        shapes.next()
    return result


def export_assembly(masks: Path, output: Path) -> dict[str, int]:
    """Write both formats and validate every delivered die layer and bump pair."""
    qubit = read_layout(masks / "qf36_tqtc_qubit.gds")
    carrier = read_layout(masks / "qf36_tqtc_carrier.gds")
    if carrier.dbu != qubit.dbu:
        raise ValueError("Die mask database units differ")
    carrier_layers = layer_map(carrier)
    mapped_carrier = {
        CARRIER_LAYERS.get(layer, layer): index for layer, index in carrier_layers.items()
    }
    qubit_layers = layer_map(qubit)
    if len(mapped_carrier) != len(carrier_layers) or qubit_layers.keys() & mapped_carrier.keys():
        raise ValueError("Die layers overlap after applying the assembly layer map")

    layout = kdb.Layout()
    layout.dbu = qubit.dbu
    top = layout.create_cell(TOP)
    qubit_cell = layout.create_cell("QUBIT_DIE")
    carrier_cell = layout.create_cell("CARRIER_DIE")
    qubit_cell.copy_tree(qubit.top_cell())
    # Renumber the two layers common to both dies before copying the carrier.
    for (layer, datatype), index in mapped_carrier.items():
        carrier.set_info(index, kdb.LayerInfo(layer, datatype))
    carrier_cell.copy_tree(carrier.top_cell())
    top.insert(kdb.CellInstArray(qubit_cell.cell_index(), kdb.Trans()))
    top.insert(kdb.CellInstArray(carrier_cell.cell_index(), CARRIER_MIRROR))

    output.mkdir(parents=True, exist_ok=True)
    for extension in ("gds", "oas"):
        path = output / f"qf36_flip_chip_assembly.{extension}"
        layout.write(str(path))
        actual = read_layout(path)
        actual_top = actual.top_cell()
        actual_layers = layer_map(actual)
        expected_layers = qubit_layers.keys() | mapped_carrier.keys()
        if (
            actual_top.name != TOP
            or actual.dbu != layout.dbu
            or actual_layers.keys() != expected_layers
        ):
            raise ValueError(f"Assembly identity or layer map mismatch in {path.name}")
        for die, layers, transform in (
            (qubit, qubit_layers, kdb.Trans()),
            (carrier, mapped_carrier, CARRIER_MIRROR),
        ):
            for pair, index in layers.items():
                expected = geometry(die.top_cell(), index).transformed(transform)
                observed = geometry(actual_top, actual_layers[pair])
                if not (expected ^ observed).is_empty():
                    raise ValueError(f"Assembly geometry differs on {pair} in {path.name}")
                if labels(die.top_cell(), index, transform) != labels(
                    actual_top, actual_layers[pair], kdb.Trans()
                ):
                    raise ValueError(f"Assembly labels differ on {pair} in {path.name}")
        counts = []
        for q_layer, c_layer in (((148, 1), (20, 2)), ((149, 1), (21, 2))):
            q_shape = geometry(actual_top, actual_layers[q_layer])
            c_shape = geometry(actual_top, actual_layers[c_layer])
            if q_shape.is_empty() or not (q_shape ^ c_shape).is_empty():
                raise ValueError(
                    f"Die bond layers {q_layer} and {c_layer} do not align in {path.name}"
                )
            counts.append(q_shape.count())
        if counts[0] != counts[1]:
            raise ValueError(f"UBM and bump counts differ in {path.name}")
    return {"layers": len(expected_layers), "bump_pairs": counts[1]}
