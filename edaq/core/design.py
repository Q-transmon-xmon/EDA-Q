"""
Design: The single source of truth for quantum chip design.

Philosophy (Inspired by Qiskit-Metal):
- All components, geometry, variables live here
- Stable ID system (IDs never reused)
- Renderers read from here, never mutate state
- Design-level variables for parametric layouts
"""

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from edaq.core.component import Component
from edaq.core.connectivity import CapacitiveLink, Connectivity, FieldLink, Net
from edaq.core.geometry import GeometryTables
from edaq.utils.exceptions import ComponentNotFoundError, NameConflictError
from edaq.utils.logger import get_logger

if TYPE_CHECKING:
    from edaq.layout.project import LayoutProject

logger = get_logger(__name__)


class Design:
    """
    Top-level container for quantum chip design.

    Attributes:
        name: Design name
        chip_size: Chip dimensions (width, height) in meters
        components: User-facing name -> Component mapping
        geometry: GeometryTables instance storing all geometry
        variables: Design-level variables for parametric design
        metadata: Additional design metadata

    Example:
        >>> design = Design(name="my_chip", chip_size=(10e-3, 10e-3))
        >>> q1 = design.add_component(Transmon, 'Q1', pos_x='1mm')
        >>> design.render('gds', 'output.gds')
    """

    def __init__(
        self,
        name: str = "quantum_chip",
        chip_size: tuple = (10e-3, 10e-3),
        metadata: dict[str, Any] | None = None,
        pdk=None,
    ):
        """
        Initialize design.

        Args:
            name: Design name
            chip_size: (width, height) in meters
            metadata: Optional metadata dictionary
        """
        self.name = name
        self.chip_size = chip_size
        self.pdk = pdk
        self.metadata = dict(metadata or {})
        self.metadata["created_at"] = datetime.now().isoformat()
        self.metadata["version"] = "4.0.0"

        # Component management
        self._components: dict[int, Component] = {}
        self._name_to_id: dict[str, int] = {}
        self._next_id: int = 0

        # Geometry storage (GeoPandas-based)
        self.geometry = GeometryTables()
        self.connectivity = Connectivity(self)
        self.topology = self.connectivity  # Compatibility for existing physical-net consumers.

        # Design variables (for parametric design)
        self.variables: dict[str, Any] = {}

        # Chip definitions (multi-chip support)
        self.chips = {"main": {"size": chip_size, "material": "Si", "thickness": 500e-6}}

        # Renderers registry
        self._renderers: dict[str, Any] = {}
        self._layout_recipe: LayoutProject | None = None
        self._layout_profile: str | None = None
        self._layout_revision: str | None = None

        logger.info(f"Design '{name}' initialized with chip size {chip_size}")

    def add_chip(
        self,
        name: str,
        size: tuple[float, float],
        *,
        material: str = "Si",
        thickness: float | None = 500e-6,
    ) -> None:
        """Register a physical die for multi-chip designs."""
        if name in self.chips:
            raise ValueError(f"Chip '{name}' already exists")
        self.chips[name] = {
            "size": tuple(size),
            "material": material,
            "thickness": thickness,
        }

    def add_net(self, name, role, endpoints, *, chip="carrier", metadata=None):
        """Add a typed routed/package net to the design topology."""
        return self.connectivity.add_net(
            name,
            role,
            endpoints,
            chip=chip,
            metadata=metadata,
        )

    def add_capacitive_link(self, name, left, right, *, gap=12e-6, metadata=None):
        """Add a non-galvanic capacitive interface between two terminals."""
        return self.connectivity.add_capacitive_link(
            name,
            left,
            right,
            gap=gap,
            metadata=metadata,
        )

    def add_component(
        self, component_class: type[Component], name: str, overwrite: bool = False, **options
    ) -> Component:
        """
        Add a component to the design.

        Args:
            component_class: Component class (e.g., Transmon)
            name: Unique component name
            overwrite: If True, replace existing component with same name
            **options: Component-specific options

        Returns:
            Created component instance

        Raises:
            NameConflictError: If name exists and overwrite=False

        Example:
            >>> q1 = design.add_component(Transmon, 'Q1', pos_x='0mm', pos_y='0mm')
        """
        if not isinstance(component_class, type) or not issubclass(component_class, Component):
            raise TypeError("component_class must be a Component subclass")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Component name must be a nonempty string")
        original = self._components.get(self._name_to_id.get(name, -1))
        previous = self._snapshot() if overwrite and original is not None else None
        # Check name conflict
        if original is not None:
            if not overwrite:
                raise NameConflictError(
                    f"Component '{name}' already exists. Use overwrite=True to replace."
                )
            self.geometry.remove_component(original.id)
            del self._components[self._name_to_id.pop(name)]

        # Assign new ID
        comp_id = self._next_id
        self._next_id += 1

        # Create component
        try:
            component = component_class(design=self, id=comp_id, name=name, **options)
        except Exception:
            if previous is not None:
                self._restore(previous)
            raise

        # Register component
        self._components[comp_id] = component
        self._name_to_id[name] = comp_id

        # Build geometry
        try:
            component.make()
            if original is not None and previous is not None:
                self._check_connected_edit(name, original.terminals, previous["connections"])
            logger.info(f"Component '{name}' (ID={comp_id}) added successfully")
        except Exception as e:
            # Rollback on failure
            if previous is not None:
                self._restore(previous)
            else:
                self.delete_component(name)
            logger.error(f"Failed to create component '{name}': {e}")
            raise

        return component

    def get_component(self, name: str) -> Component:
        """
        Get component by name.

        Args:
            name: Component name

        Returns:
            Component instance

        Raises:
            ComponentNotFoundError: If name not found
        """
        if name not in self._name_to_id:
            raise ComponentNotFoundError(f"Component '{name}' not found")

        comp_id = self._name_to_id[name]
        return self._components[comp_id]

    def delete_component(self, name: str) -> None:
        """
        Delete component and its geometry.

        Args:
            name: Component name
        """
        if name not in self._name_to_id:
            logger.warning(f"Component '{name}' not found, nothing to delete")
            return

        comp_id = self._name_to_id[name]

        # Remove geometry
        self._remove_connections(name)
        self.geometry.remove_component(comp_id)

        # Remove from registries
        del self._components[comp_id]
        del self._name_to_id[name]

        logger.info(f"Component '{name}' deleted")

    def _remove_connections(self, name):
        for kind, records in self._connections().items():
            for key, record in list(records.items()):
                if any(endpoint.component == name for endpoint in self._endpoints(record)):
                    del getattr(self.connectivity, kind)[key]

    @staticmethod
    def _endpoints(record: Net | CapacitiveLink | FieldLink):
        return record.endpoints if isinstance(record, Net) else (record.left, record.right)

    def _connections(self) -> dict[str, Mapping[str, Net | CapacitiveLink | FieldLink]]:
        return {
            "nets": self.connectivity.nets,
            "capacitive_links": self.connectivity.capacitive_links,
            "field_links": self.connectivity.field_links,
        }

    def _check_connected_edit(self, name, original_terminals, previous_connections):
        terminals = self.get_component(name).terminals
        current = self._connections()
        for kind, records in previous_connections.items():
            for key, record in records.items():
                attached = [e for e in self._endpoints(record) if e.component == name]
                for endpoint in attached:
                    before = original_terminals.get(endpoint.terminal)
                    after = terminals.get(endpoint.terminal)
                    if before is None or before != after or current[kind].get(key) != record:
                        raise ValueError(
                            f"{name}.{endpoint.terminal}: edit changes connected endpoint "
                            f"in {kind}/{key}. Edit the project and rebuild its connections."
                        )

    def _snapshot(self):
        return {
            "geometry": {
                key: getattr(self.geometry, key).copy(deep=True)
                for key in ("polygons", "paths", "points")
            },
            "components": dict(self._components),
            "names": dict(self._name_to_id),
            "next_id": self._next_id,
            "connections": {key: dict(records) for key, records in self._connections().items()},
        }

    def _restore(self, snapshot):
        for key, table in snapshot["geometry"].items():
            setattr(self.geometry, key, table)
        self._components = snapshot["components"]
        self._name_to_id = snapshot["names"]
        self._next_id = snapshot["next_id"]
        for key, records in snapshot["connections"].items():
            collection = getattr(self.connectivity, key)
            collection.clear()
            collection.update(records)

    def rebuild(self, name: str) -> None:
        """
        Rebuild component (e.g., after parameter change).

        Args:
            name: Component name
        """
        component = self.get_component(name)
        from copy import deepcopy

        previous = self._snapshot()
        state = dict(component.__dict__)
        for key in ("options", "terminals", "refpoints"):
            state[key] = deepcopy(state[key])
        ports = deepcopy(component.ports._ports)

        # Clear old geometry
        self.geometry.remove_component(component.id)

        # Regenerate
        component.terminals.clear()
        component.ports.clear()
        component.refpoints.clear()
        try:
            component.make()
            self._check_connected_edit(name, state["terminals"], previous["connections"])
        except Exception:
            self._restore(previous)
            component.__dict__.clear()
            component.__dict__.update(state)
            component.ports._ports = ports
            raise

        logger.info(f"Component '{name}' rebuilt")

    def rebuild_all(self) -> None:
        """Rebuild all components."""
        for name in list(self._name_to_id.keys()):
            self.rebuild(name)

    @property
    def components(self) -> dict[str, Component]:
        """
        User-facing components dictionary (name -> Component).

        Returns:
            Dictionary mapping names to components
        """
        return {name: self._components[comp_id] for name, comp_id in self._name_to_id.items()}

    @property
    def component_names(self) -> list[str]:
        """List of component names."""
        return list(self._name_to_id.keys())

    def set_variable(self, name: str, value: Any) -> None:
        """
        Set design-level variable.

        Example:
            >>> design.set_variable('qubit_frequency', 5.0e9)
            >>> design.set_variable('coupling_strength', '50MHz')
        """
        self.variables[name] = value
        logger.debug(f"Variable '{name}' = {value}")

    def get_variable(self, name: str, default: Any = None) -> Any:
        """Get design variable value."""
        return self.variables.get(name, default)

    def render(self, renderer_type: str, output_path: str | None = None, **kwargs) -> Any:
        """
        Render design using specified renderer.

        Args:
            renderer_type: Renderer type ('gds', 'matplotlib', 'ansys', etc.)
            output_path: Output file path (if applicable)
            **kwargs: Renderer-specific options

        Returns:
            Renderer-specific output

        Example:
            >>> design.render('gds', 'output.gds')
            >>> fig = design.render('matplotlib', show=True)
        """
        from edaq.renderers import get_renderer

        renderer = get_renderer(renderer_type, self, **kwargs)

        if output_path:
            return renderer.export(output_path)
        else:
            return renderer.render()

    def save(self, filepath: str) -> None:
        """
        Save design to file (pickle or JSON).

        Args:
            filepath: Output file path (.pkl or .json)
        """
        import json
        import pickle
        from pathlib import Path

        path = Path(filepath)

        if path.suffix == ".pkl":
            with open(path, "wb") as f:
                pickle.dump(self, f)
        elif path.suffix == ".json" and getattr(self, "_layout_recipe", None) is not None:
            from edaq.interfaces.analysis import AnalysisContext

            recipe = self._layout_recipe
            assert recipe is not None
            if self._layout_revision != AnalysisContext.for_layout(self).revision:
                raise ValueError(
                    "Edit the portable project recipe and rebuild before saving this design"
                )
            data = {
                "format": "edaq.project-design",
                "schema_version": 1,
                "profile": self._layout_profile,
                "project": recipe.document,
            }
            path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        elif path.suffix == ".json":
            data = {
                "name": self.name,
                "chip_size": self.chip_size,
                "variables": self.variables,
                "metadata": self.metadata,
                "components": {name: comp.options for name, comp in self.components.items()},
            }
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        else:
            raise ValueError(f"Unsupported file format: {path.suffix}")

        logger.info(f"Design saved to {filepath}")

    @classmethod
    def load(cls, filepath: str, *, pdk_path: str = "") -> "Design":
        """
        Load a portable project-built design or a legacy pickle.

        Args:
            filepath: Input file path

        Returns:
            Loaded Design instance
        """
        import pickle
        from pathlib import Path

        path = Path(filepath)

        if path.suffix == ".json":
            import json

            from edaq.layout.project import LayoutProject

            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("format") != "edaq.project-design" or payload.get("schema_version") != 1:
                raise ValueError("JSON needs an EDA-Q project-design recipe saved by Design.save")
            result = LayoutProject(payload["project"]).make_design(
                payload["profile"], pdk_path=pdk_path
            )
            assert isinstance(result, Design)
            return result
        if path.suffix == ".pkl":
            with open(path, "rb") as f:
                design = pickle.load(f)
        else:
            raise ValueError(f"Unsupported file format: {path.suffix}")

        logger.info(f"Design loaded from {filepath}")
        if not isinstance(design, Design):
            raise TypeError(f"Serialized design is not a Design instance: {type(design)!r}")
        return design

    def __repr__(self) -> str:
        return (
            f"Design(name='{self.name}', "
            f"num_components={len(self._components)}, "
            f"chip_size={self.chip_size})"
        )
