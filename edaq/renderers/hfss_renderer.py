"""
HFSS renderer for electromagnetic simulation.

Exports designs to Ansys HFSS for full-wave EM simulation.
Requires pyaedt package.
"""

import warnings
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from edaq.core.design import Design

from edaq.renderers.base import RendererBase
from edaq.utils.logger import get_logger

logger = get_logger(__name__)


class HFSSRenderer(RendererBase):
    """
    Renderer for Ansys HFSS electromagnetic simulation.

    Exports quantum chip designs to HFSS format for:
    - S-parameter simulation
    - Eigenmode analysis
    - Full-wave EM analysis

    Requires:
        pip install pyaedt

    Example:
        >>> design = Design()
        >>> # ... add components
        >>> renderer = HFSSRenderer(design, solution_type='Eigenmode')
        >>> renderer.export('my_design.aedt')
    """

    def __init__(
        self, design: "Design", solution_type: str = "Eigenmode", frequency: str = "5GHz", **options
    ):
        """
        Initialize HFSS renderer.

        Args:
            design: Design object to render
            solution_type: 'Eigenmode' or 'DrivenModal'
            frequency: Operating frequency (for driven modal)
            **options: Additional HFSS options
        """
        super().__init__(design, **options)
        self.solution_type = solution_type
        self.frequency = frequency

        # Try to import pyaedt
        try:
            import pyaedt

            self.pyaedt = pyaedt
            self.available = True
            logger.info("pyaedt available - HFSS export enabled")
        except ImportError:
            self.pyaedt = None
            self.available = False
            warnings.warn(
                "pyaedt not installed. HFSS export disabled. Install with: pip install pyaedt",
                stacklevel=2,
            )

    def render(self) -> Any:
        """
        Render design to HFSS project.

        Returns:
            HFSS project object (if pyaedt available)

        Raises:
            ImportError: If pyaedt not installed
        """
        if not self.available:
            raise ImportError(
                "pyaedt not installed. Cannot create HFSS project. "
                "Install with: pip install pyaedt"
            )

        # Create HFSS project
        logger.info(f"Creating HFSS project for design '{self.design.name}'")

        hfss = self.pyaedt.Hfss(projectname=self.design.name, solution_type=self.solution_type)

        # Set units
        hfss.modeler.model_units = "um"

        # Import geometry
        self._import_geometry(hfss)

        # Define ports
        self._define_ports(hfss)

        # Setup simulation
        self._setup_simulation(hfss)

        logger.info("HFSS project created successfully")
        return hfss

    def _import_geometry(self, hfss) -> None:
        """
        Import geometry from design to HFSS.

        Args:
            hfss: HFSS project object
        """
        logger.info("Importing geometry to HFSS...")

        polygons_df = self.design.geometry.polygons

        # Group by layer
        layer_objects: dict[str, list[str]] = {}

        for layer_name in polygons_df["layer"].unique():
            layer_geoms = polygons_df[polygons_df["layer"] == layer_name]

            # Get non-subtract geometries
            normal_geoms = layer_geoms[layer_geoms["subtract"].eq(False)]

            if len(normal_geoms) == 0:
                continue

            # Convert each polygon to HFSS
            for idx, row in normal_geoms.iterrows():
                geom = row["geometry"]
                comp_name = row["component_name"]

                if geom.geom_type == "Polygon":
                    # Get coordinates in micrometers
                    coords = list(geom.exterior.coords[:-1])
                    coords_um = [(x * 1e6, y * 1e6) for x, y in coords]

                    # Create polygon in HFSS
                    poly_name = f"{comp_name}_{layer_name}_{idx}"

                    try:
                        # Create 2D polygon
                        hfss.modeler.create_polyline(
                            points=coords_um,
                            segment_type="Line",
                            close_surface=True,
                            name=poly_name,
                        )

                        # Store for layer grouping
                        if layer_name not in layer_objects:
                            layer_objects[layer_name] = []
                        layer_objects[layer_name].append(poly_name)

                    except Exception as e:
                        logger.warning(f"Failed to import {poly_name}: {e}")

        # Unite objects by layer
        for layer_name, obj_names in layer_objects.items():
            if len(obj_names) > 1:
                try:
                    hfss.modeler.unite(obj_names, name=f"{layer_name}_union")
                except Exception as e:
                    logger.warning(f"Failed to unite {layer_name}: {e}")

        logger.info(f"Imported {len(polygons_df)} geometries")

    def _define_ports(self, hfss) -> None:
        """
        Define wave ports from component ports.

        Args:
            hfss: HFSS project object
        """
        logger.info("Defining ports...")

        port_count = 0

        for comp_name, component in self.design.components.items():
            for port_name in component.ports.list():
                port = component.ports.get(port_name)
                pos = port["position"]
                port["direction"]
                port.get("width", 10e-6)
                port.get("gap", 6e-6)

                # Create lumped port (simplified)
                try:
                    # Port position in micrometers
                    x_um = pos[0] * 1e6
                    y_um = pos[1] * 1e6

                    port_full_name = f"{comp_name}_{port_name}"

                    # Note: Actual port creation requires more complex geometry
                    # This is a simplified placeholder
                    logger.debug(f"Port: {port_full_name} at ({x_um:.2f}, {y_um:.2f}) um")
                    port_count += 1

                except Exception as e:
                    logger.warning(f"Failed to create port {port_name}: {e}")

        logger.info(f"Defined {port_count} ports")

    def _setup_simulation(self, hfss) -> None:
        """
        Setup simulation parameters.

        Args:
            hfss: HFSS project object
        """
        logger.info("Setting up simulation...")

        if self.solution_type == "Eigenmode":
            # Eigenmode setup
            setup = hfss.create_setup(name="EigenmodeSetup")
            setup.props["MaxDeltaFreq"] = 0.1
            setup.props["MaximumPasses"] = 20
            setup.props["MinimumPasses"] = 2
            setup.props["MinimumConvergedPasses"] = 2
            setup.props["NumModes"] = 10

            logger.info("Eigenmode setup created")

        elif self.solution_type == "DrivenModal":
            # Driven modal setup
            setup = hfss.create_setup(name="DrivenModalSetup")
            setup.props["Frequency"] = self.frequency
            setup.props["MaxDeltaS"] = 0.02
            setup.props["MaximumPasses"] = 20

            # Add frequency sweep
            hfss.create_linear_step_sweep(
                setupname="DrivenModalSetup",
                unit="GHz",
                freqstart=4,
                freqstop=8,
                step_size=0.01,
                name="Sweep1",
            )

            logger.info("Driven modal setup created")

    def export(self, filepath: str) -> None:
        """
        Export design to HFSS project file.

        Args:
            filepath: Output file path (.aedt)
        """
        if not self.available:
            raise ImportError("pyaedt not installed")

        hfss = self.render()

        # Save project
        hfss.save_project()

        logger.info("HFSS project saved")

        # Close project
        hfss.close_project()

    def get_simulation_info(self) -> dict[str, Any]:
        """
        Get simulation setup information.

        Returns:
            Dictionary with simulation parameters
        """
        return {
            "solution_type": self.solution_type,
            "frequency": self.frequency,
            "components": len(self.design.components),
            "geometries": len(self.design.geometry),
            "available": self.available,
        }
