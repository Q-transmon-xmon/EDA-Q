"""
Port management for component connections.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from edaq.core.component import Component

from edaq.utils.exceptions import PortNotFoundError


@dataclass(frozen=True)
class Terminal:
    """A semantic electrical/mechanical interface exposed by a component.

    ``PortManager`` predates the QF36 architecture and stores untyped
    dictionaries.  A terminal carries the information needed by a topology
    and router without changing that compatibility API.
    """

    component: str
    name: str
    position: tuple[float, float]
    direction: float
    node: str | None = None
    role: str | None = None
    chip: str = "main"
    interface: str = "electrical"
    width: float | None = None
    gap: float | None = None
    impedance: float | None = None
    capabilities: tuple[str, ...] = ()
    unused: str = "internal"
    max_connections: int = 1

    def __post_init__(self):
        import math

        if len(self.position) != 2 or not all(
            math.isfinite(v) for v in (*self.position, self.direction)
        ):
            raise ValueError("Terminal position and direction must be finite")
        if self.unused not in {"sealed", "open", "grounded", "required", "internal", "external"}:
            raise ValueError(f"Unknown unused-terminal policy: {self.unused}")
        if self.max_connections < 1:
            raise ValueError("Terminal capacity must be positive")

    def supports(self, capability, interface=None):
        return (capability in self.capabilities or capability == self.role) and (
            interface is None or self.interface == interface
        )


class PortManager:
    """
    Manages connection ports for a component.

    Ports define connection points with position, direction, and optional
    transmission line parameters (width, gap).

    Example:
        >>> manager = PortManager(component)
        >>> manager.add('readout', (0, 100e-6), 90, width=10e-6, gap=6e-6)
        >>> port = manager.get('readout')
        >>> print(port['position'])
    """

    def __init__(self, component: "Component"):
        """
        Initialize port manager.

        Args:
            component: Parent component
        """
        self.component = component
        self._ports: dict[str, dict] = {}

    def add(
        self,
        name: str,
        position: tuple[float, float],
        direction: float,
        width: float | None = None,
        gap: float | None = None,
        impedance: float | None = None,
        **semantic,
    ) -> None:
        """
        Add a connection port.

        Args:
            name: Port name (e.g., 'readout', 'coupler_N')
            position: (x, y) position in meters
            direction: Direction angle in degrees (0 = +X axis)
            width: Optional CPW center conductor width (m)
            gap: Optional CPW gap width (m)
            impedance: Optional characteristic impedance (Ohm)
        """
        self._ports[name] = {
            "position": position,
            "direction": direction,
            "width": width,
            "gap": gap,
            "impedance": impedance,
            **semantic,
        }

    def get(self, name: str) -> dict:
        """
        Get port by name.

        Args:
            name: Port name

        Returns:
            Port dictionary

        Raises:
            PortNotFoundError: If port not found
        """
        if name not in self._ports:
            raise PortNotFoundError(
                f"Port '{name}' not found in component '{self.component.name}'. "
                f"Available ports: {list(self._ports.keys())}"
            )
        return self._ports[name]

    def list(self) -> list[str]:
        """Get list of all port names."""
        return list(self._ports.keys())

    def remove(self, name: str) -> None:
        """Remove a port."""
        if name in self._ports:
            del self._ports[name]

    def clear(self) -> None:
        """Remove all ports."""
        self._ports.clear()

    def __len__(self) -> int:
        return len(self._ports)

    def __contains__(self, name: str) -> bool:
        return name in self._ports
