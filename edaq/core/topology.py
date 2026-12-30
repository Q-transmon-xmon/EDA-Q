"""Legacy physical connectivity imports; logical topology lives in edaq.topology."""

from .connectivity import CapacitiveLink, Connectivity, Endpoint, FieldLink, Net

Topology = Connectivity
__all__ = ["CapacitiveLink", "Connectivity", "Endpoint", "FieldLink", "Net", "Topology"]
