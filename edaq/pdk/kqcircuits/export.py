"""Lossless native KQC hierarchy export; layer/datatype are never recoded."""

from pathlib import Path

import klayout.db as kdb


def _write(artifacts, path, *, layer_bindings=None, technology=None):
    path = Path(path)
    if path.suffix.lower() not in {".gds", ".oas"}:
        raise ValueError("Use GDS or OASIS")
    layer_bindings = dict(layer_bindings or {})
    layout = kdb.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("EDAQ_KQC")
    source_targets: dict[tuple[int, int], tuple[int, int]] = {}
    target_sources: dict[tuple[int, int], tuple[int, int]] = {}
    unmapped = set()
    for artifact in artifacts:
        for row in artifact.geometry():
            if not row.get("raw") or row.get("chip") == "auxiliary":
                continue
            source = (int(row["native_layer"]), int(row["native_datatype"]))
            semantic = row["layer"]
            process_name = layer_bindings.get(semantic)
            if process_name is None or technology is None:
                unmapped.add((semantic, source))
                continue
            if process_name not in technology.layers:
                raise ValueError(
                    f"KQCircuits layer {semantic!r} maps to unknown PDK layer {process_name!r}"
                )
            target = technology.layers[process_name]
            target_pair = (int(target.layer), int(target.datatype))
            if source in source_targets and source_targets[source] != target_pair:
                raise ValueError(f"Native KQCircuits layer {source} has conflicting PDK mappings")
            if target_pair in target_sources and target_sources[target_pair] != source:
                raise ValueError(
                    f"Multiple native KQCircuits layers map to PDK layer {target_pair}"
                )
            source_targets[source] = target_pair
            target_sources[target_pair] = source
        cell = layout.create_cell(artifact.name)
        cell.copy_tree(artifact.cell)
        top.insert(kdb.CellInstArray(cell.cell_index(), kdb.Trans()))
    layer_indices = {
        (layout.get_info(index).layer, layout.get_info(index).datatype): index
        for index in layout.layer_indices()
    }
    # Move mapped layers through temporary identities so swaps cannot overwrite one another.
    mapped_indices = {
        source: layer_indices[source] for source in source_targets if source in layer_indices
    }
    temporary_base = (
        max((layout.get_info(i).layer for i in layout.layer_indices()), default=0) + 1000
    )
    for offset, (_, index) in enumerate(mapped_indices.items()):
        layout.set_info(index, kdb.LayerInfo(temporary_base + offset, 0))
    final_pairs = {source_targets.get(source, source) for source in layer_indices}
    if len(final_pairs) != len(layer_indices):
        raise ValueError("Mapped KQCircuits layers collide with another native/PDK layer")
    for source, index in mapped_indices.items():
        target = source_targets[source]
        layout.set_info(index, kdb.LayerInfo(*target))
    # Flattened integer polygons are validated independently of native hierarchy.
    expected = {
        (layout.get_info(i).layer, layout.get_info(i).datatype): kdb.Region(top.begin_shapes_rec(i))
        .merged()
        .dup()
        for i in layout.layer_indices()
    }
    options = kdb.SaveLayoutOptions()
    options.set_format_from_filename(str(path))
    options.add_cell(top.cell_index())
    path.parent.mkdir(parents=True, exist_ok=True)

    def mismatches():
        layout.write(str(path), options)
        loaded = kdb.Layout()
        loaded.read(str(path))
        return [
            key
            for key, region in expected.items()
            if not (
                kdb.Region(loaded.cell("EDAQ_KQC").begin_shapes_rec(loaded.layer(*key))).merged()
                ^ region
            ).is_empty()
        ]

    flattened = mismatches()
    if flattened:
        # Arbitrary-angle hierarchy and GDS hole slits can round off-grid.
        # Re-serialize only the affected layers in the proven assembly grid.
        from edaq.core.polygon_export import _fracture_for_serialization

        for layer in flattened:
            index = layout.layer(*layer)
            region = expected[layer].dup()
            layout.clear_layer(index)
            top.shapes(index).insert(_fracture_for_serialization(region))
        failed = mismatches()
        if failed:
            raise ValueError(f"Native KQC readback differs on layers {failed}")
    return {
        "format": path.suffix[1:],
        "passed": True,
        "layers_checked": len(expected),
        "flattened_layers": flattened,
        "semantics": "mapped_pdk_layers_with_native_fallback_not_process_qualification",
        "layer_mapping": {
            f"{source[0]}/{source[1]}": f"{target[0]}/{target[1]}"
            for source, target in source_targets.items()
        },
        "unmapped_native_layers": sorted({name for name, _ in unmapped}),
        "grid_m": 1e-9,
    }
