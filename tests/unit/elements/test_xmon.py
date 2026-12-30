"""Unit tests for Xmon qubit component."""

import numpy as np

from edaq.elements.qubits.xmon import Xmon


class TestXmonCreation:
    """Test Xmon component creation."""

    def test_default_parameters(self, design):
        """Test with default parameters."""
        xmon = design.add_component(Xmon, "X1")

        assert np.isclose(xmon.arm_length, 200e-6)
        assert np.isclose(xmon.arm_width, 40e-6)
        assert np.isclose(xmon.center_size, 60e-6)

    def test_custom_parameters(self, design):
        """Test with custom parameters."""
        xmon = design.add_component(
            Xmon, "X1", arm_length="250um", arm_width="50um", center_size="80um"
        )

        assert np.isclose(xmon.arm_length, 250e-6)
        assert np.isclose(xmon.arm_width, 50e-6)
        assert np.isclose(xmon.center_size, 80e-6)


class TestXmonGeometry:
    """Test Xmon geometry."""

    def test_cross_shape_created(self, design):
        """Test that cross geometry is created."""
        design.add_component(Xmon, "X1")

        base_metal = design.geometry.polygons[design.geometry.polygons["layer"] == "base_metal"]
        # Should have cross shape
        assert len(base_metal) >= 1

    def test_junction_created(self, design):
        """Test junction layer."""
        design.add_component(Xmon, "X1")

        junction = design.geometry.polygons[design.geometry.polygons["layer"] == "junction"]
        assert len(junction) == 1


class TestXmonPorts:
    """Test Xmon ports."""

    def test_four_ports_created(self, design):
        """Test that 4 symmetric ports are created."""
        xmon = design.add_component(Xmon, "X1")

        assert len(xmon.ports) == 4
        assert "control_N" in xmon.ports
        assert "control_E" in xmon.ports
        assert "control_S" in xmon.ports
        assert "control_W" in xmon.ports

    def test_port_directions(self, design):
        """Test port directions."""
        xmon = design.add_component(Xmon, "X1")

        assert xmon.ports.get("control_N")["direction"] == 90
        assert xmon.ports.get("control_E")["direction"] == 0
        assert xmon.ports.get("control_S")["direction"] == 270
        assert xmon.ports.get("control_W")["direction"] == 180
