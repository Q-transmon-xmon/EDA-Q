"""Deprecated aliases; logical input is topology and device models live in devices."""

from edaq.devices.library import ComponentLibrary, ComponentModel
from edaq.interfaces.connections import resolve_couplings, select_terminal, terminal_states
from edaq.layout.presets import rectangular_topology
from edaq.topology.spec import CouplingSpec, DeviceSpec, TopologySpec

CircuitSpec = TopologySpec
rectangular_circuit = rectangular_topology
__all__ = [
    "CircuitSpec",
    "CouplingSpec",
    "DeviceSpec",
    "ComponentLibrary",
    "ComponentModel",
    "rectangular_circuit",
    "resolve_couplings",
    "select_terminal",
    "terminal_states",
]
