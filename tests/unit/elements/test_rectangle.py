"""Unit tests for Rectangle component."""

import numpy as np

from edaq.elements.shapes import Rectangle


class TestRectangleCreation:
    """Test Rectangle component creation."""

    def test_default_parameters(self, design):
        """Test with default parameters."""
        rect = design.add_component(Rectangle, "R1")

        # Check defaults (converted to meters)
        assert np.isclose(rect.width, 100e-6)
        assert np.isclose(rect.height, 50e-6)

    def test_custom_parameters(self, design):
        """Test with custom parameters."""
        rect = design.add_component(
            Rectangle, "R1", width="200um", height="100um", pos_x="1mm", pos_y="2mm"
        )

        assert np.isclose(rect.width, 200e-6)
        assert np.isclose(rect.height, 100e-6)
        assert np.isclose(rect.pos_x, 1e-3)
        assert np.isclose(rect.pos_y, 2e-3)

    def test_geometry_created(self, design):
        """Test that geometry is created."""
        design.add_component(Rectangle, "R1")

        # Should have geometry in table
        assert len(design.geometry) > 0

        # Should be on base_metal layer
        geom_table = design.geometry.polygons
        assert len(geom_table) == 1
        assert geom_table.iloc[0]["layer"] == "base_metal"

    def test_ports_created(self, design):
        """Test that ports are created."""
        rect = design.add_component(Rectangle, "R1")

        # Should have 4 ports
        assert len(rect.ports) == 4
        assert "top" in rect.ports
        assert "right" in rect.ports
        assert "bottom" in rect.ports
        assert "left" in rect.ports

    def test_refpoints_created(self, design):
        """Test that reference points are created."""
        rect = design.add_component(Rectangle, "R1")

        assert "origin" in rect.refpoints
        assert "center" in rect.refpoints
