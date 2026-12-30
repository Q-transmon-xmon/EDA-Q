"""Unit tests for CPW transmission line."""

import numpy as np

from edaq.elements.transmission_lines.cpw import CPW


class TestCPWCreation:
    """Test CPW creation."""

    def test_default_parameters(self, design):
        """Test with default parameters."""
        cpw = design.add_component(CPW, "TL1")

        assert np.isclose(cpw.width, 10e-6)
        assert np.isclose(cpw.gap, 6e-6)

    def test_custom_path(self, design):
        """Test with custom start/end points."""
        cpw = design.add_component(
            CPW, "TL1", start_point=[0, 0], end_point=[1e-3, 0], width="12um", gap="8um"
        )

        assert cpw.start_point == [0, 0]
        assert cpw.end_point == [1e-3, 0]
        assert np.isclose(cpw.width, 12e-6)


class TestCPWGeometry:
    """Test CPW geometry generation."""

    def test_geometry_created(self, design):
        """Test that geometry is created."""
        design.add_component(CPW, "TL1", start_point=[0, 0], end_point=[1e-3, 0])

        assert len(design.geometry) > 0

    def test_ground_gaps_created(self, design):
        """Test that ground gaps are created."""
        design.add_component(CPW, "TL1")

        subtract = design.geometry.polygons[design.geometry.polygons["subtract"].eq(True)]
        assert len(subtract) >= 1


class TestCPWPorts:
    """Test CPW ports."""

    def test_two_ports_created(self, design):
        """Test that start and end ports are created."""
        cpw = design.add_component(CPW, "TL1")

        assert "start" in cpw.ports
        assert "end" in cpw.ports


class TestCPWLength:
    """Test CPW length calculation."""

    def test_straight_length(self, design):
        """Test length calculation for straight CPW."""
        cpw = design.add_component(
            CPW, "TL1", start_point=[0, 0], end_point=[1e-3, 0], meander=False
        )

        length = cpw.get_length()
        assert np.isclose(length, 1e-3)

    def test_meandered_length_longer(self, design):
        """Test that meandered CPW is longer than straight distance."""
        cpw = design.add_component(
            CPW,
            "TL1",
            start_point=[0, 0],
            end_point=[1e-3, 0],
            meander=True,
            meander_amplitude="50um",
            meander_period="100um",
        )

        length = cpw.get_length()
        straight_distance = 1e-3
        assert length > straight_distance
