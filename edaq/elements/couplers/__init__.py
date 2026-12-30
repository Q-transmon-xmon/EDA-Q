"""Coupler components."""

from edaq.elements.couplers.capacitive_coupler import CapacitiveCoupler
from edaq.elements.couplers.tunable_coupler import TunableCoupler

__all__ = ["CapacitiveCoupler", "TunableCoupler", "QF36Coupler"]


def __getattr__(name):
    if name == "QF36Coupler":
        from edaq.elements.couplers.qf36_coupler import QF36Coupler

        return QF36Coupler
    raise AttributeError(name)
