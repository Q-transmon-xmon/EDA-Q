"""Stable, client-neutral tools for intelligent EDA-Q workflows."""

__all__ = ["call_tool", "list_tools"]


def __getattr__(name):
    if name in __all__:
        from . import tools

        return getattr(tools, name)
    raise AttributeError(name)
