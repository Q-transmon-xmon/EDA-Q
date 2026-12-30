"""
GDS renderer for exporting designs to GDSII format.

Supports both gdspy and gdstk backends for maximum compatibility.
"""

from pathlib import Path
from typing import TYPE_CHECKING, Any

from shapely.affinity import scale as scale_geometry

if TYPE_CHECKING:
    from edaq.core.design import Design

from edaq.renderers.base import RendererBase
from edaq.utils.logger import get_logger

logger = get_logger(__name__)


class GDSRenderer(RendererBase):
    """
    Renderer for exporting designs to GDSII format.

    Supports two backends:
    - gdspy: Legacy, widely compatible
    - gdstk: Modern, faster performance

    Example:
        >>> design = Design()
        >>> # ... add components
        >>> renderer = GDSRenderer(design)
        >>> renderer.export('output.gds')
    """

    def __init__(
        self,
        design: "Design",
        backend: str = "gdstk",
        unit: float = 1e-6,
        precision: float = 1e-9,
        chip: str | None = None,
        mirror_x: bool = False,
        include_helpers: bool = False,
        **options,
    ):
        """
        Initialize GDS renderer.

        Args:
            design: Design object to render
            backend: 'gdspy' or 'gdstk'
            unit: Unit size in meters (default: 1μm)
            precision: Precision in meters (default: 1nm)
            **options: Additional backend-specific options
        """
        super().__init__(design, **options)
        self.backend = backend
        self.unit = unit
        self.precision = precision
        # QF36 is a two-die assembly.  These filters keep a mask export from
        # accidentally mixing quantum and carrier geometry, while ``mirror_x``
        # applies the carrier-mask reflection at the export boundary.
        self.chip = chip
        self.mirror_x = mirror_x
        self.include_helpers = include_helpers

        # Try to import the backend
        if backend == "gdspy":
            try:
                import gdspy

                self.gds_module = gdspy
                logger.info("Using gdspy backend")
            except ImportError as exc:
                raise ImportError("gdspy not installed. Install with: pip install gdspy") from exc

        elif backend == "gdstk":
            try:
                import gdstk

                self.gds_module = gdstk
                logger.info("Using gdstk backend")
            except ImportError as exc:
                raise ImportError("gdstk not installed. Install with: pip install gdstk") from exc

        else:
            raise ValueError(f"Unknown backend: {backend}. Use 'gdspy' or 'gdstk'")

    def render(self) -> Any:
        """
        Render design to GDS library object.

        Returns:
            GDS library object (gdspy.GdsLibrary or gdstk.Library)
        """
        if self.backend == "gdspy":
            return self._render_gdspy()
        else:
            return self._render_gdstk()

    def _render_gdspy(self) -> Any:
        """Render using gdspy backend."""
        import gdspy

        # Create library
        lib = gdspy.GdsLibrary(unit=self.unit, precision=self.precision)

        # Create main cell
        cell = lib.new_cell(self.design.name)

        # Process geometry tables
        logger.info(f"Processing {len(self.design.geometry)} geometry entries")

        # Get all polygons
        polygons_df = self._polygons_for_export()

        # Group by layer
        for layer_name in polygons_df["layer"].unique():
            layer_geoms = polygons_df[polygons_df["layer"] == layer_name]

            # Determine layer number (simplified mapping)
            layer_num = self._get_layer_number(layer_name)

            for _idx, row in layer_geoms.iterrows():
                geom = row["geometry"]
                is_subtract = row["subtract"]

                # Convert Shapely geometry to gdspy polygon
                if geom.geom_type == "Polygon":
                    cell.add(self._gdspy_rings(gdspy, geom, layer_num, is_subtract))

                elif geom.geom_type == "MultiPolygon":
                    # Handle multiple polygons
                    for poly_geom in geom.geoms:
                        cell.add(self._gdspy_rings(gdspy, poly_geom, layer_num, is_subtract))

        logger.info(f"GDS library created with cell '{self.design.name}'")
        return lib

    def _render_gdstk(self) -> Any:
        """Render using gdstk backend."""
        import gdstk

        # Create library
        lib = gdstk.Library(unit=self.unit, precision=self.precision)

        # Create main cell
        cell = lib.new_cell(self.design.name)

        # Process geometry
        logger.info(f"Processing {len(self.design.geometry)} geometry entries")

        polygons_df = self._polygons_for_export()

        for layer_name in polygons_df["layer"].unique():
            layer_geoms = polygons_df[polygons_df["layer"] == layer_name]
            layer_num = self._get_layer_number(layer_name)

            for _idx, row in layer_geoms.iterrows():
                geom = row["geometry"]
                is_subtract = row["subtract"]

                if geom.geom_type == "Polygon":
                    cell.add(*self._gdstk_rings(gdstk, geom, layer_num, is_subtract))

                elif geom.geom_type == "MultiPolygon":
                    for poly_geom in geom.geoms:
                        cell.add(*self._gdstk_rings(gdstk, poly_geom, layer_num, is_subtract))

        logger.info(f"GDS library created with cell '{self.design.name}'")
        return lib

    def export(self, filepath: str) -> None:
        """
        Export design to GDS file.

        Args:
            filepath: Output file path (e.g., 'output.gds')
        """
        lib = self.render()

        # Write to file
        output_path = Path(filepath)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if self.backend == "gdspy":
            lib.write_gds(str(output_path))
        else:
            lib.write_gds(str(output_path))

        logger.info(f"GDS file written to {filepath}")
        return

    def _get_layer_number(self, layer_name: str) -> int:
        """
        Map layer name to GDS layer number.

        Args:
            layer_name: Layer name (e.g., 'base_metal', 'junction')

        Returns:
            Layer number (integer)
        """
        # Standard layer mapping
        layer_map = {
            "base_metal": 1,
            "junction": 2,
            "patch": 4,
            "airbridge": 3,
            "etch": 4,
            "restrict": 5,
            "text": 10,
            "marker": 11,
        }

        return layer_map.get(layer_name, 0)

    def _gdspy_rings(self, gdspy, geom, layer_num, subtract):
        """Resolve real holes; datatype is a shape attribute, not a Boolean."""
        datatype = 1 if subtract else 0
        outer = gdspy.Polygon(
            [(x / self.unit, y / self.unit) for x, y in geom.exterior.coords[:-1]],
            layer=layer_num,
            datatype=datatype,
        )
        holes = [
            gdspy.Polygon(
                [(x / self.unit, y / self.unit) for x, y in ring.coords[:-1]],
            )
            for ring in geom.interiors
        ]
        if not holes:
            return [outer]
        result = gdspy.boolean(
            outer,
            holes,
            "not",
            precision=self.precision / self.unit,
            layer=layer_num,
            datatype=datatype,
        )
        return [] if result is None else [result]

    def _gdstk_rings(self, gdstk, geom, layer_num, subtract):
        datatype = 1 if subtract else 0
        outer = gdstk.Polygon(
            [(x / self.unit, y / self.unit) for x, y in geom.exterior.coords[:-1]],
            layer=layer_num,
            datatype=datatype,
        )
        holes = [
            gdstk.Polygon(
                [(x / self.unit, y / self.unit) for x, y in ring.coords[:-1]],
            )
            for ring in geom.interiors
        ]
        if not holes:
            return [outer]
        return gdstk.boolean(
            outer,
            holes,
            "not",
            precision=self.precision / self.unit,
            layer=layer_num,
            datatype=datatype,
        )

    def get_statistics(self) -> dict[str, Any]:
        """
        Get rendering statistics.

        Returns:
            Dictionary with statistics
        """
        polygons_df = self._polygons_for_export()

        stats: dict[str, Any] = {
            "total_polygons": len(polygons_df),
            "layers": {},
            "components": len(self.design.components),
        }

        # Per-layer statistics
        for layer_name in polygons_df["layer"].unique():
            layer_geoms = polygons_df[polygons_df["layer"] == layer_name]
            stats["layers"][layer_name] = {
                "count": len(layer_geoms),
                "subtract": len(layer_geoms[layer_geoms["subtract"].eq(True)]),
                "normal": len(layer_geoms[layer_geoms["subtract"].eq(False)]),
            }

        return stats

    def _polygons_for_export(self):
        """Return the selected, exportable geometry rows.

        Helper shapes are construction aids (for example the oxide opening
        used to describe a Josephson junction) and must not become mask
        polygons.  A chip filter is especially important for QF36 because
        quantum and carrier coordinates intentionally share one assembly
        frame.
        """
        polygons = self.design.geometry.polygons
        if not self.include_helpers:
            polygons = polygons[polygons["helper"].eq(False)]
        if self.chip is not None:
            polygons = polygons[polygons["chip"] == self.chip]
        if self.mirror_x and len(polygons):
            polygons = polygons.copy()
            polygons["geometry"] = polygons["geometry"].map(
                lambda geom: scale_geometry(geom, xfact=-1, yfact=1, origin=(0, 0))
            )
        return polygons
