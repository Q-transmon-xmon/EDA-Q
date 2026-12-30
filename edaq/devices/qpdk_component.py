"""Native QPDK cells in the EDA-Q Design and ComponentLibrary contracts."""

from edaq.core.component import Component
from edaq.core.parameters import Param
from edaq.devices.library import ComponentLibrary, ComponentModel
from edaq.pdk.qpdk.provider import QPDKProvider
from edaq.pdk.qpdk.runtime import _geometry, _place


class QPDKComponent(Component):
    """A placed QPDK cell with its original layer and port metadata."""

    element = Param("String", "QPDK cell factory", default="xmon_transmon")
    native_options = Param("Dict", "Factory parameters (lengths in micrometres)", default={})
    terminal_bindings = Param("Dict", "Explicit EDA-Q terminal semantics", default={})

    def make(self):
        """Build native geometry and register terminals and placement refpoints."""
        provider = self.design.pdk
        if not isinstance(provider, QPDKProvider):
            raise ValueError("QPDKComponent requires QPDKProvider")
        provider.technology.require_model(self.element)
        placed, ports, settings = _place(
            provider,
            self.element,
            self.native_options,
            x_m=self.pos_x,
            y_m=self.pos_y,
            angle_deg=self.rotation,
        )
        if unknown := self.terminal_bindings.keys() - ports.keys():
            raise ValueError(f"QPDK binding refers to absent ports: {sorted(unknown)}")
        for geometry, layer, subtract, helper in _geometry(provider, placed, self.element):
            self.add_geometry(geometry, layer, subtract=subtract, helper=helper)
        for name, pin in ports.items():
            binding = self.terminal_bindings.get(name)
            if pin["native_type"] == "placement":
                self.add_refpoint(name, pin["position"])
                if binding is None:
                    continue
            if binding is not None and (
                not isinstance(binding, dict)
                or binding.keys()
                - {
                    "interface",
                    "role",
                    "node",
                    "gap",
                    "impedance",
                    "capabilities",
                    "unused",
                    "max_connections",
                }
            ):
                raise ValueError(f"{self.element}.{name}: invalid QPDK terminal binding")
            self.add_terminal(
                name,
                pin["position"],
                pin["direction"],
                **{
                    "interface": "electrical",
                    "width": pin["width"],
                    "unused": "external",
                    **(binding or {}),
                },
            )
        self._native_placement = placed
        self.metadata = {"native_ports": ports}
        self.analysis_model = {"factory": self.element, "settings": settings}

    def get_contact_points(self):
        """Return EDA-Q terminal positions in metres."""
        return {name: terminal.position for name, terminal in self.terminals.items()}


def qpdk_component_library(provider, library=None):
    """Register the upstream cell factories in the common component library."""
    library = library if library is not None else ComponentLibrary()
    for identifier in provider.catalog.elements:
        library.register_device(
            identifier, ComponentModel(QPDKComponent, identifier, {"element": identifier})
        )
    return library
