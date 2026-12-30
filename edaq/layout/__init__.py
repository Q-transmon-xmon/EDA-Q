"""Automatic placement/routing; present backend preserves scpd planar behavior."""

from edaq.devices.defaults import default_library

from .assembly import build_layout
from .geosynth import plan_geosynth
from .placement import infer_grid_positions, place_topology
from .routing import RoutingPolicy, cpw_route_factory, route_bands, route_geosynth

__all__ = [
    "build_layout",
    "place_topology",
    "infer_grid_positions",
    "RoutingPolicy",
    "default_library",
    "cpw_route_factory",
    "route_bands",
    "route_geosynth",
    "plan_geosynth",
]
