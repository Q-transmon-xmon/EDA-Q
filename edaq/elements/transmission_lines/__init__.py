"""Transmission line components."""

from edaq.elements.transmission_lines.cpw import CPW

__all__ = ["CPW", "QF36Route"]


def __getattr__(name):
    if name == "QF36Route":
        from edaq.elements.transmission_lines.qf36_route import QF36Route

        return QF36Route
    raise AttributeError(name)
