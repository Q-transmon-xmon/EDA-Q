"""Compatibility imports for the former separately installed QPDK backend."""

from edaq.pdk.qpdk import QPDKProvider as Provider
from edaq.pdk.qpdk._project import _export as export
from edaq.pdk.qpdk._project import _validate as validate
from edaq.pdk.registry import get_project_backend

backend = get_project_backend("qpdk")
__all__ = ["Provider", "backend", "export", "validate"]
