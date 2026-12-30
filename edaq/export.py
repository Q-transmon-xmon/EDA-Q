"""Export compiled mask semantics through the selected process layer map."""

import json
from dataclasses import asdict
from pathlib import Path

import klayout.db as kdb

from edaq.core.polygon_export import fracture_positive
from edaq.pdk.qfoundry import DBU, box
from edaq.verification import component_regions, resolved_masks, validate_compiled


def fracture_mask(design, chip, region, regions):
    """Break hole polygons on straight access bands before GDS serialization.

    KLayout's implicit hole slits can intersect a sampled arc off-grid. Explicit
    partitions keep the union exact and are checked again after both exports.
    """
    if design.metadata.get("package_fanout", {}).get("layout") == "four_sides":
        # Four-edge routes enclose holes at several orientations. Cutting at
        # the old left/right pad x can intersect a sampled arc off-grid.
        return fracture_positive(region)
    size = design.chips[chip]["size"]
    half = max(size) * 5e5
    pieces = kdb.Region()
    if chip == "carrier":
        from edaq.core.routing import RoutedComponent

        for item in design.components.values():
            if not isinstance(item, RoutedComponent):
                continue
            core = regions[item.name, "base_metal", False]
            envelope = regions[item.name, "base_metal", True]
            gap = envelope - core
            if item.package_ports:
                x = item.package_ports[0][0] * 1e6
                pieces += gap & box(-half, -half, x, half)
                pieces += gap & box(x, -half, half, half)
            else:
                y = item.centerline_points[0][1] * 1e6 + 80
                pieces += gap & box(-half, -half, half, y)
                pieces += gap & box(-half, y, half, half)
    else:
        ys = sorted(
            {
                -half,
                half,
                *(
                    c.pos_y * 1e6 + dy
                    for c in design.components.values()
                    if c.chip == chip
                    for dy in (-90, 90)
                ),
            }
        )
        for low, high in zip(ys, ys[1:], strict=False):
            pieces += region & box(-half, low, half, high)
    # Normalize before comparing: overlapping fragments can acquire integer-grid
    # edge differences when merged, even if an unmerged XOR appears empty.
    # Native hole serialization is exact for those archived masks.
    return pieces if (pieces.merged() ^ region).is_empty() else region


def export_compiled(design, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    report = validate_compiled(design)
    (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not report["geometry_passed"]:
        raise ValueError(f"Export blocked by geometry checks; see {output / 'verification.json'}")
    regions = component_regions(design)
    masks = resolved_masks(design, regions)
    tech = design.pdk.technology
    paths, readback = {}, []
    for chip, mask in masks.items():
        layout = kdb.Layout()
        layout.dbu = DBU
        top = layout.create_cell(f"{design.name}_{chip}".upper())
        physical = {}
        for semantic, layer in tech.layers.items():
            if semantic == "base_metal":
                region = mask["gap"] if layer.polarity == "negative" else mask["metal"]
            else:
                if layer.polarity != "positive":
                    raise ValueError(f"Backend does not support negative {semantic!r} masks")
                region = kdb.Region()
                for item in design.components.values():
                    if item.chip == chip:
                        region += regions.get((item.name, semantic, False), kdb.Region())
                region.merge()
            if semantic == "base_metal" and layer.polarity == "negative":
                partitioned = fracture_mask(design, chip, region, regions)
            else:
                partitioned = fracture_positive(region)
            stored = (
                partitioned.transformed(kdb.ICplxTrans(kdb.ICplxTrans.M90))
                if chip == "carrier"
                else partitioned
            )
            top.shapes(layout.layer(layer.layer, layer.datatype)).insert(stored)
            physical[semantic] = (
                region.transformed(kdb.ICplxTrans(kdb.ICplxTrans.M90))
                if chip == "carrier"
                else region.dup()
            ).merged()
        if "ground_bump_policy" in design.metadata:
            from edaq.packaging import disk

            policy = design.metadata["ground_bump_policy"]
            for semantic, layer in tech.bonding_layers[chip].items():
                region = kdb.Region()
                diameter = policy["ubm_um" if semantic == "ubm" else "diameter_um"]
                for x, y in design.metadata["ground_bumps_um"]:
                    region += disk(x, y, diameter)
                if chip == "carrier":
                    region.transform(kdb.ICplxTrans(kdb.ICplxTrans.M90))
                top.shapes(layout.layer(layer.layer, layer.datatype)).insert(region)
                physical[semantic] = region
        for ext in ("gds", "oas"):
            path = output / f"{design.name.lower()}_{chip}.{ext}"
            layout.write(str(path))
            loaded = kdb.Layout()
            loaded.read(str(path))
            for semantic, source in physical.items():
                layer = tech.layers.get(semantic) or tech.bonding_layers[chip][semantic]
                actual = kdb.Region(
                    loaded.top_cell().begin_shapes_rec(loaded.layer(layer.layer, layer.datatype))
                ).merged()
                delta = (actual ^ source).merged()
                readback.append(
                    {
                        "file": path.name,
                        "mask": semantic,
                        "passed": delta.is_empty(),
                        "difference_area_um2": delta.area() * DBU**2,
                    }
                )
            paths[chip + "_" + ext] = str(path)
    report["mask_readback"] = readback
    report["geometry_passed"] = report["geometry_passed"] and all(r["passed"] for r in readback)
    (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    manifest = {
        "name": design.name,
        "metadata": design.metadata,
        "technology": asdict(tech),
        "fabrication_released": False,
        "components": [
            {
                "name": c.name,
                "model": type(c).__name__,
                "options": c.options,
                "terminals": [asdict(t) for t in c.terminals.values()],
            }
            for c in design.components.values()
        ],
        "capacitive_links": [asdict(c) for c in design.connectivity.capacitive_links.values()],
        "field_links": [asdict(c) for c in design.connectivity.field_links.values()],
        "nets": [asdict(c) for c in design.connectivity.nets.values()],
    }
    (output / "design.json").write_text(
        json.dumps(
            manifest, indent=2, default=lambda o: sorted(o) if isinstance(o, frozenset) else str(o)
        ),
        encoding="utf-8",
    )
    if not report["geometry_passed"]:
        raise ValueError("Exported masks failed physical readback")
    return paths
