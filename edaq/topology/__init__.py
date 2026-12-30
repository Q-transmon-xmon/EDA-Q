"""Topology design: custom graphs and registered algorithm-generated graphs."""

from .algorithms import (
    TopologyAlgorithms,
    default_algorithms,
    generate_topology,
    original_edaq_algorithm,
)
from .graph import TopologyGraph, custom_topology, from_edaq_options
from .spec import CouplingSpec, DeviceSpec, TopologySpec


def rectangular_topology(*args, **kwargs):
    """Array layout preset. New topology-only designs use generate_topology('grid')."""
    from edaq.layout.presets import rectangular_topology as preset

    return preset(*args, **kwargs)


__all__ = [
    "TopologyGraph",
    "TopologySpec",
    "DeviceSpec",
    "CouplingSpec",
    "custom_topology",
    "generate_topology",
    "TopologyAlgorithms",
    "default_algorithms",
    "from_edaq_options",
    "original_edaq_algorithm",
    "rectangular_topology",
]
