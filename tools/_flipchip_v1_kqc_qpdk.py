"""Adapt native shunt capacitor electrodes to the SC-CHIP-PDK SQUID and bandages."""

import hashlib
import os
from importlib.metadata import version
from pathlib import Path

import klayout.db as k

DBU = 0.001


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _layer(layout, pair):
    index = layout.find_layer(*pair)
    if index is None:
        raise ValueError(f"Missing template layer {pair}")
    return k.Region(layout.top_cell().begin_shapes_rec(index)).merged()


def _kqc(catalog, width, outer):
    from kqcircuits.defaults import default_faces

    from edaq.pdk.kqcircuits.runtime import KQSession

    settings = {
        "with_squid": False,
        "island_island_gap": 40,
        "island1_extent": [width, outer - 20],
        "island2_extent": [width, outer - 20],
        "island1_r": 35,
        "island2_r": 35,
    }
    identifier = "kqc.qubits.DoublePads"
    cell = KQSession(catalog).create(identifier, options=settings)
    layout = cell.session.layout
    pair = default_faces["1t1"]["base_metal_gap_wo_grid"]
    etch = k.Region(cell.native.begin_shapes_rec(layout.layer(pair)))
    # This window is wholly within DoublePads' rectangular ground gap and ends
    # below its readout coupler. Complementing the etch yields the two islands.
    window = k.DBox(-width / 2 - 1, -outer - 1, width / 2 + 1, outer + 1)
    metal = k.Region(window.to_itype(layout.dbu)) - etch
    probes = cell.reference_points()
    probe_names = ["probe_island_1", "probe_island_2"]
    points = [[round(v * 1e6, 6) for v in probes[name]] for name in probe_names]
    return metal, {
        "native_cell": identifier,
        "parameters_um": settings,
        "source": "kqcircuits/qubits/double_pads.py",
        "source_sha256": _digest(catalog.root / "qubits/double_pads.py"),
        "native_layer": f"1t1_base_metal_gap_wo_grid ({pair.layer}/{pair.datatype})",
        "native_to_template_rotation_deg": 0,
        "native_pad_probes_um": dict(zip(probe_names, points, strict=True)),
    }


def _qpdk(catalog, width, outer):
    from qpdk import LAYER

    settings = {"pad_size": (outer - 27, width), "pad_gap": 54.0}
    cell = catalog.create("double_pad_transmon", **settings)
    if cell.kcl.dbu != DBU:
        raise ValueError("Unexpected QPDK grid")
    pair = LAYER.M1_DRAW
    index = cell.kcl.layout.layer(pair.layer, pair.datatype)
    metal = k.Region(cell.kdb_cell.begin_shapes_rec(index)).merged()
    return metal.transformed(k.Trans(k.Trans.R90)), {
        "native_cell": "qpdk.cells.double_pad_transmon",
        "parameters_um": settings,
        "source": "qpdk/cells/transmon.py",
        "source_sha256": _digest(catalog.root / "cells/transmon.py"),
        "native_layer": f"M1_DRAW ({pair.layer}/{pair.datatype})",
        "native_to_template_rotation_deg": 90,
        "native_pad_ports_um": {
            port.name: list(port.center) for port in cell.ports if "pad" in port.name
        },
    }


def _write_cell(catalog, factory, source, destination):
    template = k.Layout()
    template.read(str(source))
    if template.dbu != DBU:
        raise ValueError("Unexpected SC-CHIP-PDK grid")
    junctions = _layer(template, (2, 0))
    bandages = _layer(template, (4, 0))
    if junctions.count() != 2 or bandages.count() != 4:
        raise ValueError("Expected two foundry junction branches and four bandages")
    positive_layers = [(200, 0), (200, 1)]
    positives = [_layer(template, pair) for pair in positive_layers]
    bounds = positives[0].bbox()
    native, info = factory(catalog, bounds.width() * DBU, bounds.top * DBU)
    # The bandage landing apertures and nearby base-metal fingers belong to
    # the foundry. Transfer the native plate geometry everywhere outside them.
    contact_window = k.Region((junctions + bandages).bbox().enlarged(6000))
    native_pads = sorted(native.merged().each(), key=lambda p: -p.bbox().center().y)
    if len(native_pads) != 2:
        raise ValueError("Native cell must expose two separate shunt electrodes")
    out = k.Layout()
    out.dbu = DBU
    cell = out.create_cell(destination.stem.upper())
    report = []
    for pair, original, pad in zip(positive_layers, positives, native_pads, strict=True):
        body = k.Region(pad)
        landings = original & contact_window
        overlap = body & landings
        final = ((body - contact_window) + landings).merged()
        delta = (final ^ original).area()
        if (
            final.count() != 1
            or overlap.is_empty()
            or delta <= 0
            or final.bbox() != original.bbox()
        ):
            raise ValueError(f"Disconnected electrode or invalid coupling edges on {pair}")
        if not ((final ^ original) & (bandages + junctions)).is_empty():
            raise ValueError(f"Foundry landing changed on {pair}")
        contacts = (final & bandages).merged()
        if contacts.count() != 2:
            raise ValueError(f"Expected two distinct SQUID branch contacts on {pair}")
        cell.shapes(out.layer(*pair)).insert(final)
        report.append(
            {
                "layer": f"{pair[0]}/{pair[1]}",
                "plate_landing_overlap_um2": round(overlap.area() * DBU**2, 6),
                "native_plate_outside_contact_window_um2": round(
                    (body - contact_window).area() * DBU**2, 6
                ),
                "shape_xor_vs_foundry_um2": round(delta * DBU**2, 6),
                "base_to_bandage_overlap_um2": sorted(
                    round(p.area() * DBU**2, 6) for p in contacts.each()
                ),
            }
        )
    for pair, region in [((2, 0), junctions), ((4, 0), bandages)]:
        cell.shapes(out.layer(*pair)).insert(region)
    out.write(str(destination))
    readback = k.Layout()
    readback.read(str(destination))
    for pair in [*positive_layers, (2, 0), (4, 0)]:
        if not (_layer(out, pair) ^ _layer(readback, pair)).is_empty():
            raise ValueError(f"Template OAS readback mismatch on {pair}")
    if (
        _layer(readback, positive_layers[0]) + _layer(readback, positive_layers[1])
    ).merged().count() != 2:
        raise ValueError("Shorted shunt capacitor")
    return {
        **info,
        "foundry_template": "cells/" + source.name,
        "foundry_template_sha256": _digest(source),
        "adapted_template_sha256": _digest(destination),
        "electrodes": report,
        "junction_branches": junctions.count(),
        "foundry_bandages": bandages.count(),
    }


def write_library_cells(variant: str, pdk_root: Path, cells_dir: Path) -> dict:
    """Write two local templates and return the native geometry and contact evidence."""
    if variant == "kqcircuits":
        from edaq.pdk.kqcircuits.catalog import KQCatalog, _load_kqcircuits

        catalog = KQCatalog(os.environ.get("EDAQ_KQC_SOURCE", ""))
        _load_kqcircuits(catalog.root)
        factory = _kqc
    elif variant == "qpdk":
        from edaq.pdk.qpdk.catalog import QPDKCatalog

        catalog = QPDKCatalog(os.environ.get("EDAQ_QPDK_SOURCE", ""))
        factory = _qpdk
    else:
        raise ValueError(f"Unknown electrode library {variant}")
    cells_dir = Path(cells_dir)
    if cells_dir.resolve() == (Path(pdk_root) / "cells").resolve():
        raise ValueError("The destination must be separate from the foundry PDK")
    cells_dir.mkdir(parents=True, exist_ok=True)
    templates = {}
    for name in ["transmon", "coupler"]:
        filename = name + ".oas"
        templates[name] = _write_cell(
            catalog, factory, Path(pdk_root) / "cells" / filename, cells_dir / filename
        )
    return {
        "library": variant,
        "installed_distribution_version": version(variant),
        "templates": templates,
    }
