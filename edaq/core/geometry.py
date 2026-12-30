"""
Geometry management using GeoPandas.

This module provides a table-based storage for component geometry,
inspired by Qiskit-Metal's QGeometryTables.
"""

import math
from typing import Any

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, MultiPolygon, Polygon

from edaq.utils.logger import get_logger

logger = get_logger(__name__)


class GeometryTables:
    """
    Manages geometry for all components in a design.

    Uses GeoPandas DataFrames to store geometry with spatial indexing.

    Attributes:
        polygons: GeoDataFrame for polygon geometry
        paths: GeoDataFrame for path geometry
        points: GeoDataFrame for point markers
    """

    def __init__(self):
        """Initialize empty geometry tables."""
        # Polygon table
        self.polygons = gpd.GeoDataFrame(
            columns=[
                "component_id",
                "component_name",
                "geometry",
                "layer",
                "subtract",
                "helper",
                "chip",
            ],
            geometry="geometry",
        )

        # Path table
        self.paths = gpd.GeoDataFrame(
            columns=[
                "component_id",
                "component_name",
                "geometry",
                "layer",
                "width",
                "chip",
                "helper",
                "subtract",
            ],
            geometry="geometry",
        )

        # Point markers table
        self.points = gpd.GeoDataFrame(
            columns=["component_id", "component_name", "geometry", "name", "chip"],
            geometry="geometry",
        )

    def add(
        self,
        component_id: int,
        component_name: str,
        geometry: Any,
        layer: str,
        subtract: bool = False,
        helper: bool = False,
        chip: str = "main",
        *,
        width_m: float | None = None,
    ) -> None:
        """
        Add geometry to tables.

        Args:
            component_id: Component ID
            component_name: Component name
            geometry: Shapely geometry object
            layer: Layer name (e.g., 'base_metal', 'junction')
            subtract: If True, this is a ground plane cutout
            helper: If True, this is a helper shape (not exported)
            chip: Target chip name
        """
        if width_m is not None:
            if not isinstance(geometry, LineString) or not math.isfinite(width_m) or width_m <= 0:
                raise ValueError(
                    "A path width requires a LineString and a positive width in metres"
                )
            geometry = geometry.buffer(width_m / 2, cap_style="flat", join_style="mitre")
        if isinstance(geometry, MultiPolygon):
            # Explode a compound geometry into one row per part so that
            # downstream renderers see plain Polygons only.
            for part in geometry.geoms:
                self.add(
                    component_id=component_id,
                    component_name=component_name,
                    geometry=part,
                    layer=layer,
                    subtract=subtract,
                    helper=helper,
                    chip=chip,
                )
            return

        if isinstance(geometry, (Polygon, LineString)):
            # Add to appropriate table
            if isinstance(geometry, Polygon):
                new_row = gpd.GeoDataFrame(
                    [
                        {
                            "component_id": component_id,
                            "component_name": component_name,
                            "geometry": geometry,
                            "layer": layer,
                            "subtract": subtract,
                            "helper": helper,
                            "chip": chip,
                        }
                    ],
                    geometry="geometry",
                )

                self.polygons = pd.concat([self.polygons, new_row], ignore_index=True)

            elif isinstance(geometry, LineString):
                # Extract width if available
                width = getattr(geometry, "width", None)

                new_row = gpd.GeoDataFrame(
                    [
                        {
                            "component_id": component_id,
                            "component_name": component_name,
                            "geometry": geometry,
                            "layer": layer,
                            "width": width,
                            "helper": helper,
                            "subtract": subtract,
                            "chip": chip,
                        }
                    ],
                    geometry="geometry",
                )

                self.paths = pd.concat([self.paths, new_row], ignore_index=True)

        else:
            logger.warning(f"Unsupported geometry type: {type(geometry)}")

    def remove_component(self, component_id: int) -> None:
        """
        Remove all geometry for a component.

        Args:
            component_id: Component ID to remove
        """
        self.polygons = self.polygons[self.polygons["component_id"] != component_id]
        self.paths = self.paths[self.paths["component_id"] != component_id]
        self.points = self.points[self.points["component_id"] != component_id]

    def get_component_geometry(self, component_id: int) -> gpd.GeoDataFrame:
        """
        Get all geometry for a component.

        Args:
            component_id: Component ID

        Returns:
            GeoDataFrame with component geometry
        """
        poly = self.polygons[self.polygons["component_id"] == component_id]
        path = self.paths[self.paths["component_id"] == component_id]

        return pd.concat([poly, path], ignore_index=True)

    def get_component_bbox(self, component_id: int) -> tuple[float, float, float, float]:
        """
        Get bounding box for a component.

        Args:
            component_id: Component ID

        Returns:
            (min_x, min_y, max_x, max_y)
        """
        geom = self.get_component_geometry(component_id)

        if len(geom) == 0:
            return (0, 0, 0, 0)

        bounds = geom.total_bounds  # (minx, miny, maxx, maxy)
        return tuple(bounds)

    def get_layer_geometry(self, layer: str) -> gpd.GeoDataFrame:
        """
        Get all geometry on a specific layer.

        Args:
            layer: Layer name

        Returns:
            GeoDataFrame with layer geometry
        """
        poly = self.polygons[self.polygons["layer"] == layer]
        path = self.paths[self.paths["layer"] == layer]

        return pd.concat([poly, path], ignore_index=True)

    def clear(self) -> None:
        """Clear all geometry."""
        self.polygons = self.polygons.iloc[0:0]
        self.paths = self.paths.iloc[0:0]
        self.points = self.points.iloc[0:0]

    def __len__(self) -> int:
        """Total number of geometry entries."""
        return len(self.polygons) + len(self.paths) + len(self.points)
