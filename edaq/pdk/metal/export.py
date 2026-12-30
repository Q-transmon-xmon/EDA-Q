"""Lossless raw qgeometry review export, distinct from foundry mask synthesis."""

from pathlib import Path

import klayout.db as kdb

from edaq.core.polygon_export import _fracture_for_serialization
from edaq.pdk.qfoundry import DBU, to_region


def write_review_geometry(rows, path):
    """Per-chip review: datatype = 4 * datatype_base + geometry kind (0..3).

    A PDK datatype is retained as a four-slot group, never silently discarded.
    These remain review semantics, not the PDK's resolved fabrication masks.
    """
    path = Path(path)
    if path.suffix.lower() not in {".gds", ".oas"}:
        raise ValueError("Metal review export supports .gds and .oas")
    layout = kdb.Layout()
    layout.dbu = DBU
    expected: dict[tuple[str, str, int], kdb.Region] = {}
    cells: dict[str, kdb.Cell] = {}
    zero_area: list[dict[str, object]] = []
    for row in rows:
        region = to_region(row["geometry"])
        if row["geometry"].area == 0 and region.is_empty():
            zero_area.append(
                {
                    "name": row["name"],
                    "chip": row["chip"],
                    "policy": "Native zero-area polygon retained in source provenance; no mask area",
                }
            )
            continue
        if not row["geometry"].is_valid:
            raise ValueError(f"Invalid native Metal geometry: {row['name']}")
        datatype = 3 if row["simulation_junction"] else 2 if row["helper"] else int(row["subtract"])
        datatype += 4 * int(row.get("datatype_base", 0))
        key = row["chip"], row["layer"], datatype
        expected.setdefault(key, kdb.Region())
        expected[key] += region
    for (chip, layer, datatype), region in expected.items():
        if chip not in cells:
            cells[chip] = layout.create_cell(chip)
        cells[chip].shapes(layout.layer(int(layer), datatype)).insert(
            _fracture_for_serialization(region.merged())
        )
    if not cells:
        layout.create_cell("pins_only")
    path.parent.mkdir(parents=True, exist_ok=True)
    layout.write(str(path))
    loaded = kdb.Layout()
    loaded.read(str(path))
    for (chip, layer, datatype), region in expected.items():
        actual = kdb.Region(
            loaded.cell(chip).begin_shapes_rec(loaded.layer(int(layer), datatype))
        ).merged()
        if not (actual ^ region.merged()).is_empty():
            raise ValueError(f"Metal raw geometry readback differs on {chip}/{layer}/{datatype}")
    return {
        "format": path.suffix[1:],
        "layers_checked": len(expected),
        "passed": True,
        "semantics": "raw_review_not_fabrication_masks",
        "grid_m": 1e-9,
        "zero_area_native_rows": zero_area,
    }
