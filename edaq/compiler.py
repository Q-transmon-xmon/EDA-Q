"""Deprecated import bridge. Use edaq.layout.build_layout."""

import warnings

from edaq.layout import RoutingPolicy, build_layout, cpw_route_factory, default_library, route_bands


def compile_circuit(*args, **kwargs):
    warnings.warn(
        "Use edaq.layout.build_layout(topology, placement, ...)", DeprecationWarning, stacklevel=2
    )
    if "circuit" in kwargs:
        kwargs["topology"] = kwargs.pop("circuit")
    return build_layout(*args, **kwargs)


__all__ = [
    "RoutingPolicy",
    "compile_circuit",
    "cpw_route_factory",
    "default_library",
    "route_bands",
]
