"""Qubit components."""

from edaq.elements.qubits.fluxonium import Fluxonium
from edaq.elements.qubits.transmon import Transmon
from edaq.elements.qubits.xmon import Xmon

__all__ = ["Transmon", "Xmon", "Fluxonium", "QF36Qubit"]


def __getattr__(name):
    if name == "QF36Qubit":
        from edaq.elements.qubits.qf36_qubit import QF36Qubit

        return QF36Qubit
    raise AttributeError(name)
