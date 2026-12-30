"""
EDA-Q: Quantum Chip Electronic Design Automation Toolkit

A comprehensive EDA toolkit for designing quantum chips across multiple
physical platforms: superconducting, ion trap, and photonic.

Example:
    >>> from edaq.core import Design
    >>> from edaq.elements.qubits import Transmon
    >>>
    >>> design = Design(name="my_chip", chip_size=(10e-3, 10e-3))
    >>> q1 = design.add_component(Transmon, 'Q1', pos_x='0mm', pos_y='0mm')
    >>> design.render('gds', 'output.gds')
"""

from edaq.__version__ import __version__

__all__ = ["__version__"]
