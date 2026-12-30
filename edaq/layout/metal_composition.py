"""Metal adapter for the shared native composition and routing engine."""

from edaq.devices.metal_component import import_metal_component
from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal.catalog import _internal_links
from edaq.pdk.metal.export import write_review_geometry
from edaq.pdk.metal.runtime import MetalSession

from .native_composition import NativeLayout


class MetalLayout(NativeLayout):
    """Shared native Metal session, PDK-bound composition and planar routing.

    Inherits add, interfaces, replace, align, place_topology, couple, connect,
    route, verify, to_design and write from NativeLayout. Native options use
    upstream units; public placement and connection lengths use SI metres.
    """

    _route_model = "metal.tlines.PolylineCPW"
    _metadata_key = "metal_composition"
    _import_component = staticmethod(import_metal_component)
    _default_provider = staticmethod(MetalProvider)

    def _new_session(self, variables):
        return MetalSession(self.provider.catalog, variables=variables)

    def _default_bindings(self):
        return {"1": "base_metal"}

    def _geometry(self, cell):
        return cell.geometry()

    def _delete(self, name):
        self.session.design.delete_component(name)

    def _internal_links(self, cell):
        return _internal_links(
            cell.identifier.rsplit(".", 1)[-1], [p["name"] for p in cell.ports()]
        )

    def _pin_termination(self, cell):
        marker = cell.identifier.rsplit(".", 1)[-1]
        if marker not in {"OpenToGround", "ShortToGround"}:
            return None
        return int(cell.component.parse_options().layer), (
            "open" if marker == "OpenToGround" else "grounded"
        )

    def _route_options(self, points, profile, pin):
        return {
            "points": [[v / self.session.scale for v in p] for p in points],
            "trace_width": f"{profile.width}m",
            "trace_gap": f"{profile.gap}m",
            "fillet": f"{profile.radius}m",
            "chip": pin["chip"],
            "layer": pin["layer"],
        }

    def _connect_native(self, endpoint, name, port):
        native = self.cells[endpoint[0]].component
        if not self.session.design.connect_pins(
            native.id, endpoint[1], self.cells[name].component.id, port
        ):
            raise ValueError(f"{name}: native pin already connected; rebuild the connection plan")

    def _write_geometry(self, path):
        rows = []
        for cell in self.cells.values():
            for row in cell.geometry():
                target = self.provider.technology.layers.get(
                    self.layer_bindings.get(str(row["layer"]))
                )
                rows.append(
                    {
                        **row,
                        "layer": target.layer if target else row["layer"],
                        "datatype_base": target.datatype if target else 0,
                    }
                )
        return write_review_geometry(rows, path)
