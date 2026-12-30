"""Place native QPDK geometry and write hierarchical KLayout masks."""

from importlib import import_module
from pathlib import Path

from shapely.geometry import Polygon

from .catalog import _activate


def _place(provider, identifier, options, *, x_m, y_m, angle_deg):
    gf = import_module("gdsfactory")
    with _activate(provider.catalog._native):
        cell = provider.catalog.create(identifier, **options)
        placed = gf.Component()
        virtual = isinstance(cell, gf.ComponentAllAngle)
        ref = placed.add_ref_off_grid(cell) if virtual else placed.add_ref(cell)
        ref.drotate(angle_deg)
        ref.dmove((x_m * 1e6, y_m * 1e6))
        ports = {}
        for pin in ref.ports:
            x, y = pin.dcenter
            layer = placed.kcl.layout.get_info(int(pin.layer))
            ports[pin.name] = {
                "position": (x * 1e-6, y * 1e-6),
                "direction": float(pin.orientation),
                "width": pin.dwidth * 1e-6,
                "layer": (layer.layer, layer.datatype),
                "native_type": pin.port_type,
            }
        if virtual:
            placed.insert_vinsts()
        return placed, ports, cell.settings.model_dump()


def _geometry(provider, placed, identifier):
    bindings = {
        (mask.layer, mask.datatype): (name, mask.polarity)
        for name, mask in provider.technology.layers.items()
    }
    helper_pairs = {provider.layer_map[name] for name in provider.helper_layers}
    dbu_m = placed.kcl.dbu * 1e-6
    with _activate(provider.catalog._native):
        polygons = placed.get_polygons(by="tuple", merge=True)
    for pair, items in polygons.items():
        if pair not in bindings:
            raise ValueError(f"{identifier}: native layer {pair} is absent from the selected QPDK")
        name, polarity = bindings[pair]
        for polygon in items:
            shell = [(v.x * dbu_m, v.y * dbu_m) for v in polygon.each_point_hull()]
            holes = [
                [(v.x * dbu_m, v.y * dbu_m) for v in polygon.each_point_hole(i)]
                for i in range(polygon.holes())
            ]
            yield Polygon(shell, holes), name, polarity == "negative", pair in helper_pairs


def export_qpdk_layout(design, path: str | Path, *, chip="main", cell="QPDK_MAIN") -> Path:
    """Export a chip's native QPDK hierarchy to GDS or OASIS, retaining intent layers."""
    from edaq.devices.qpdk_component import QPDKComponent

    from .provider import QPDKProvider

    path = Path(path)
    if path.suffix.lower() not in {".gds", ".oas", ".oasis"}:
        raise ValueError("QPDK native export requires a .gds, .oas or .oasis path")
    if not isinstance(design.pdk, QPDKProvider):
        raise ValueError("QPDK native export requires a QPDKProvider design")
    components = [component for component in design.components.values() if component.chip == chip]
    if not components or any(not isinstance(component, QPDKComponent) for component in components):
        raise ValueError(f"Chip {chip!r} must contain native QPDK components only")

    kdb = import_module("klayout.db")
    with _activate(design.pdk.catalog._native):
        layout = kdb.Layout()
        layout.dbu = design.pdk.technology.rules.grid * 1e6
        top = layout.create_cell(cell)
        # Merge placements in their original database before copying the tree to
        # preserve shared device cells and their exact instance transforms.
        gf = import_module("gdsfactory")
        native = gf.Component()
        try:
            for component in components:
                for original in component._native_placement.insts:
                    placed = native.add_ref(original.cell)
                    placed.dcplx_trans = original.dcplx_trans
            top.copy_tree(native.kdb_cell)
        finally:
            native.delete()
        path.parent.mkdir(parents=True, exist_ok=True)
        layout.write(str(path))
    return path
