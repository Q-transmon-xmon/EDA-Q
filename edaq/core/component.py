"""
Component: Base class for all quantum chip components.

Inspired by:
- Qiskit-Metal's QComponent (make() pattern)
- KQCircuits' Element (Param system)
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from edaq.core.parameters import Param, parse_options
from edaq.core.ports import PortManager, Terminal
from edaq.utils.logger import get_logger

if TYPE_CHECKING:
    from edaq.core.design import Design

logger = get_logger(__name__)


class Component(ABC):
    """
    Abstract base class for all components.

    Subclasses must:
    1. Define parameters as class attributes using Param()
    2. Implement make() method to generate geometry
    3. Implement get_contact_points() to expose routing interfaces

    Design Philosophy (from scpd project):
    - Components own geometry, not routing
    - Contact points are computed from position and role, not stored
    - CPW parameters belong to signal types, not components
    - Topology drives which contact points are active

    Attributes:
        design: Parent design object
        id: Unique component ID (stable, never reused)
        name: User-facing name (can be changed)
        options: Parsed parameter values
        ports: Port manager (deprecated, use get_contact_points())

    Example:
        >>> class MyQubit(Qubit):
        ...     width = Param('Length', 'Qubit width', default='400um')
        ...     height = Param('Length', 'Qubit height', default='200um')
        ...
        ...     def make(self):
        ...         rect = create_rectangle(self.width, self.height)
        ...         self.add_geometry(rect, layer='base_metal')
        ...
        ...     def get_contact_points(self):
        ...         x0, y0 = self.pos_x, self.pos_y
        ...         return {
        ...             "drive": (x0 + offset, y0),
        ...             "flux": (x0, y0 + offset),
        ...             "readout": (x0, y0 - offset),
        ...         }
    """

    # Default parameters (can be overridden by subclasses)
    pos_x = Param("Length", "X position", default="0um")
    pos_y = Param("Length", "Y position", default="0um")
    rotation = Param("Angle", "Rotation angle", default="0deg")
    chip = Param("String", "Target chip name", default="main")

    def __init__(self, design: "Design", id: int, name: str, **options):
        """
        Initialize component.

        Args:
            design: Parent design
            id: Unique component ID
            name: Component name
            **options: Parameter overrides
        """
        self.design = design
        self.id = id
        self.name = name

        # Parse and validate options
        self.options = parse_options(self.__class__, options)

        # Port management
        self.ports = PortManager(self)
        # Typed interfaces used by topology and routing.  ``ports`` remains
        # as a compatibility projection for pre-v4 components.
        self.terminals: dict[str, Terminal] = {}

        # Reference points (for alignment)
        self.refpoints: dict[str, tuple[float, float]] = {}

        logger.debug(f"Component {name} (ID={id}) initialized")

    @abstractmethod
    def make(self) -> None:
        """
        Generate component geometry.

        This method must be implemented by subclasses.
        It should:
        1. Calculate geometry based on self.options
        2. Call self.add_geometry() to register shapes
        3. Define ports using self.ports.add()
        4. Set reference points in self.refpoints

        Raises:
            NotImplementedError: If not implemented by subclass
        """
        raise NotImplementedError(f"{self.__class__.__name__} must implement make() method")

    def add_geometry(
        self,
        geometry: Any,
        layer: str,
        subtract: bool = False,
        helper: bool = False,
        *,
        width_m: float | None = None,
        chip: str | None = None,
    ) -> None:
        """
        Add geometry to design's geometry tables.

        Args:
            geometry: Shapely Polygon/LineString or gdspy polygon
            layer: Layer name (e.g., 'base_metal', 'junction')
            subtract: If True, this is a ground plane cutout
            helper: If True, this is a helper shape (not exported)
        """
        if chip is not None and chip not in self.design.chips:
            raise ValueError(f"Unknown target chip {chip!r}")
        self.design.geometry.add(
            component_id=self.id,
            component_name=self.name,
            geometry=geometry,
            layer=layer,
            subtract=subtract,
            helper=helper,
            chip=chip if chip is not None else self.options["chip"],
            width_m=width_m,
        )

    def add_port(
        self,
        name: str,
        position: tuple[float, float],
        direction: float,
        width: float | None = None,
        gap: float | None = None,
    ) -> None:
        """
        Add connection port.

        Args:
            name: Port name (e.g., 'readout', 'coupler_north')
            position: (x, y) in meters
            direction: Direction angle in degrees (0 = +X)
            width: Optional CPW center conductor width
            gap: Optional CPW gap width
        """
        self.ports.add(name, position, direction, width, gap)

    def add_terminal(
        self,
        name: str,
        position: tuple[float, float],
        direction: float,
        *,
        node: str | None = None,
        role: str | None = None,
        interface: str = "electrical",
        chip: str | None = None,
        width: float | None = None,
        gap: float | None = None,
        impedance: float | None = None,
        capabilities: tuple[str, ...] = (),
        unused: str = "internal",
        max_connections: int = 1,
    ) -> Terminal:
        """Register a typed component terminal.

        The terminal is also mirrored into :attr:`ports`, so routers written
        against the original API continue to work.  Positions are assembly
        coordinates in metres and directions are degrees counter-clockwise
        from +X.
        """
        point = (float(position[0]), float(position[1]))
        terminal = Terminal(
            component=self.name,
            name=name,
            position=point,
            direction=float(direction),
            node=node,
            role=role,
            chip=chip or self.options.get("chip", "main"),
            interface=interface,
            width=width,
            gap=gap,
            impedance=impedance,
            capabilities=tuple(capabilities),
            unused=unused,
            max_connections=max_connections,
        )
        self.terminals[name] = terminal
        self.ports.add(
            name,
            point,
            float(direction),
            width,
            gap,
            impedance,
            node=node,
            role=role,
            interface=interface,
            chip=terminal.chip,
        )
        return terminal

    def get_terminal(self, name: str) -> Terminal:
        """Return a typed terminal by name."""
        try:
            return self.terminals[name]
        except KeyError as exc:
            raise KeyError(
                f"Terminal '{name}' not found in component '{self.name}'. "
                f"Available terminals: {list(self.terminals)}"
            ) from exc

    def add_refpoint(self, name: str, position: tuple[float, float]) -> None:
        """
        Add reference point for alignment.

        Args:
            name: Reference point name (e.g., 'origin', 'pad_center')
            position: (x, y) in meters
        """
        self.refpoints[name] = position

    def get_bounding_box(self) -> tuple[float, float, float, float]:
        """
        Get component bounding box.

        Returns:
            (min_x, min_y, max_x, max_y) in meters
        """
        return self.design.geometry.get_component_bbox(self.id)

    @abstractmethod
    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return routing contact points in assembly coordinates.

        This is the primary interface for routers. Contact points are computed
        dynamically from the component's position and geometry, not stored.

        Returns:
            Dictionary mapping contact point names to (x, y) coordinates in meters.
            The exact keys depend on the component type (defined in subclasses):
            - Qubits: "drive", "flux", "readout", optionally "coupler_N/E/S/W"
            - Resonators: "input", "output"
            - TransmissionLines: "start", "end"

        Example:
            >>> q1 = design.add_component(Transmon, 'Q1', pos_x='1mm', pos_y='2mm')
            >>> points = q1.get_contact_points()
            >>> points['drive']  # (0.00102, 0.002) in meters
        """
        pass

    def update_options(self, **new_options) -> None:
        """
        Update component parameters and rebuild.

        Args:
            **new_options: New parameter values

        Example:
            >>> q1.update_options(width='500um', height='250um')
        """
        previous = self.options
        self.options = parse_options(self.__class__, {**self.options, **new_options})
        try:
            self.design.rebuild(self.name)
        except Exception:
            self.options = previous
            raise

    def __getattr__(self, name: str) -> Any:
        """
        Allow direct access to options via attributes.

        Example:
            >>> q1.width  # equivalent to q1.options['width']
        """
        if "options" in self.__dict__ and name in self.options:
            return self.options[name]
        raise AttributeError(f"'{self.__class__.__name__}' object has no attribute '{name}'")

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name='{self.name}', id={self.id})"
