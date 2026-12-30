"""Integrate shunt pads from native sources with the Flip-Chip V1 junction contact stack."""

import hashlib
from pathlib import Path

import klayout.db as kdb


def source_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_template(pdk_root, cells_dir, template, generate):
    source = pdk_root / "cells" / (template + ".oas")
    layout = kdb.Layout()
    layout.read(str(source))
    top = layout.top_cell()
    dbu = layout.dbu
    layers = [layout.find_layer(200, side) for side in (0, 1)]
    old = [kdb.Region(top.begin_shapes_rec(index)).merged() for index in layers]
    upper, lower = (island.bbox() for island in old)
    if top.child_instances() or dbu != 0.001 or old[0].count() != 1:
        raise ValueError(f"{template}: expected flat Flip-Chip V1 cell on the 1 nm grid")
    if old[1].count() != 1 or upper.transformed(kdb.Trans.M0) != lower:
        raise ValueError(f"{template}: expected mirror-symmetric island extents")
    detail = {
        layer: kdb.Region(top.begin_shapes_rec(layout.find_layer(layer, 0))).merged()
        for layer in (2, 4)
    }
    if detail[2].count() != 2 or detail[4].count() != 4:
        raise ValueError(f"{template}: expected two junctions and four contact patches")
    electrodes = generate(
        upper.width() * dbu,
        upper.height() * dbu,
        (upper.bottom - lower.top) * dbu,
        template,
    )
    islands = []
    evidence = []
    for electrode, reference, index in zip(electrodes, old, layers, strict=True):
        native, provenance = electrode
        if native.bbox() != reference.bbox():
            raise ValueError(f"{template}: generated island has incorrect coupling extents")

        # Reproduce only the contact recesses under the Flip-Chip V1 bandage metal.
        patches = detail[4]
        recess = (kdb.Region(reference.bbox()) - reference) & patches
        island = (native - recess).merged()
        if island.count() != 1 or (island ^ reference).is_empty():
            raise ValueError(f"{template}: expected a distinct, continuous native island")
        if ((island ^ reference) & (patches + detail[2])).area() != 0:
            raise ValueError(f"{template}: junction or patch interfaces changed")
        contacts = (patches & island).merged()
        if contacts.count() != 2:
            raise ValueError(f"{template}: expected overlap with two contact patches per island")
        islands.append(island)
        shapes = top.shapes(index)
        shapes.clear()
        shapes.insert(island)
        evidence.append(
            {
                **provenance,
                "native_area_um2": native.area() * dbu**2,
                "contact_recess_area_um2": recess.area() * dbu**2,
                "island_area_um2": island.area() * dbu**2,
                "xor_against_reference_um2": (island ^ reference).area() * dbu**2,
                "contact_overlap_um2": contacts.area() * dbu**2,
            }
        )
    if (islands[0] + islands[1]).merged().count() != 2:
        raise ValueError(f"{template}: island short")
    output = cells_dir / source.name
    layout.write(str(output))
    check = kdb.Layout()
    check.read(str(output))
    for pair, expected in {
        (200, 0): islands[0],
        (200, 1): islands[1],
        (2, 0): detail[2],
        (4, 0): detail[4],
    }.items():
        actual = kdb.Region(check.top_cell().begin_shapes_rec(check.find_layer(*pair)))
        if not (actual ^ expected).is_empty():
            raise ValueError(f"{output}: OASIS readback changed layer {pair}")
    return {
        "source_template_sha256": source_sha(source),
        "generated_template_sha256": source_sha(output),
        "native_electrodes": evidence,
    }
