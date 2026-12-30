"""KQCircuits adapter for the shared native composition engine."""

import math

from edaq.devices.kqcircuits_component import import_kqc_component
from edaq.pdk.kqcircuits import KQProvider, KQSession
from edaq.pdk.kqcircuits.export import _write

from .native_composition import NativeLayout


class KQLayout(NativeLayout):
    """PDK-guided KQC placement, replacement, coupling, routing and native export.

    Inherits the same API as MetalLayout. Native options are in micrometres;
    placement/connection lengths are SI metres. Multiple physical faces stay
    distinct, and automatic cross-face transitions require explicit adapters.
    """

    _route_model = "kqc.elements.WaveguideCoplanar"
    _metadata_key = "kqcircuits_composition"
    _default_provider = staticmethod(KQProvider)
    _import_component = staticmethod(import_kqc_component)

    def __init__(
        self,
        provider=None,
        *,
        name="kqcircuits_composition",
        chip_size=(10e-3, 10e-3),
        variables=None,
        layer_bindings=None,
    ):
        super().__init__(
            provider,
            name=name,
            chip_size=chip_size,
            variables=variables,
            layer_bindings=layer_bindings,
        )

    def _new_session(self, variables):
        return KQSession(self.provider.catalog, variables=variables)

    def _default_bindings(self):
        return {key: key for key in self.provider.technology.layers}

    def _geometry(self, cell):
        return [r for r in cell.geometry() if not r["raw"]]

    def _check_layers(self, rows):
        super()._check_layers(rows)

    def _delete(self, name):
        self.session._delete(name)

    def _internal_links(self, cell):
        return ()

    def _route_options(self, points, profile, pin):
        import klayout.db as kdb

        return {
            "path": kdb.DPath([kdb.DPoint(x * 1e6, y * 1e6) for x, y in points], 0),
            "a": profile.width * 1e6,
            "b": profile.gap * 1e6,
            "r": profile.radius * 1e6,
            "face_ids": [pin["chip"]],
            "add_metal": True,
        }

    def _prepare_route_cell(self, cell, profile, pins):
        import klayout.db as kdb
        from kqcircuits.defaults import default_faces

        layout = cell.session.layout
        half_width = 0.5e6 * profile.width
        outer = half_width + 1e6 * profile.gap
        # Rotate the joint once on the global grid. Two PCells rounded
        # independently at a zero-overlap seam can leave an unetched bridge.
        lap, rounding = 16 * layout.dbu, 2 * layout.dbu
        for pin in pins:
            direction = pin["direction"]
            if math.isclose(direction / 90, round(direction / 90), abs_tol=1e-10):
                continue
            face = default_faces[pin["chip"]]
            x, y = (1e6 * coordinate for coordinate in pin["position"])
            frame = kdb.DCplxTrans(1, direction, False, x, y)
            gap = layout.layer(face["base_metal_gap_wo_grid"])
            metal = layout.layer(face["base_metal_addition"])
            cross_section = (
                (gap, -outer - rounding, -half_width + rounding),
                (gap, half_width - rounding, outer + rounding),
                (metal, -half_width, half_width),
            )
            for layer, y0, y1 in cross_section:
                region = frame * kdb.DPolygon(kdb.DBox(-lap, y0, lap, y1))
                cell.cell.shapes(layer).insert(region.to_itype(layout.dbu))

    def _connect_native(self, endpoint, name, port):
        self.session._connect(tuple(endpoint), (name, port))

    def _write_geometry(self, path):
        return _write(
            list(self.cells.values()),
            path,
            layer_bindings=self.layer_bindings,
            technology=self.provider.technology,
        )
