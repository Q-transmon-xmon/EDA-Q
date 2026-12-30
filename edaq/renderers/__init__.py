"""Renderer modules for exporting designs."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from edaq.core.design import Design

from edaq.renderers.base import RendererBase
from edaq.renderers.gds_renderer import GDSRenderer
from edaq.renderers.hfss_renderer import HFSSRenderer
from edaq.renderers.matplotlib_renderer import MatplotlibRenderer


def get_renderer(renderer_type: str, design: "Design", **kwargs):
    """
    Factory function to get renderer by type.

    Args:
        renderer_type: Type of renderer ('gds', 'matplotlib', 'hfss', etc.)
        design: Design object
        **kwargs: Renderer-specific options

    Returns:
        Renderer instance

    Example:
        >>> renderer = get_renderer('gds', design)
        >>> renderer.export('output.gds')
        >>> renderer = get_renderer('hfss', design, solution_type='Eigenmode')
        >>> renderer.export('simulation.aedt')
    """
    renderers = {
        "gds": GDSRenderer,
        "matplotlib": MatplotlibRenderer,
        "mpl": MatplotlibRenderer,  # Alias
        "hfss": HFSSRenderer,
        "ansys": HFSSRenderer,  # Alias
    }

    if renderer_type not in renderers:
        available = ", ".join(set(renderers.keys()))
        raise ValueError(f"Unknown renderer type: '{renderer_type}'. Available: {available}")

    return renderers[renderer_type](design, **kwargs)


__all__ = [
    "RendererBase",
    "GDSRenderer",
    "MatplotlibRenderer",
    "HFSSRenderer",
    "get_renderer",
]
