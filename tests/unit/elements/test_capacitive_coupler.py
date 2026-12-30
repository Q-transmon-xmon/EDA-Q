"""Unit tests for CapacitiveCoupler component."""

import numpy as np

from edaq.elements.couplers.capacitive_coupler import CapacitiveCoupler


class TestCapacitiveCouplerCreation:
    """Test coupler creation."""

    def test_default_parameters(self, design):
        """Test with default parameters."""
        coupler = design.add_component(CapacitiveCoupler, "C1")

        assert coupler.finger_count == 5
        assert np.isclose(coupler.finger_length, 80e-6)
        assert np.isclose(coupler.finger_width, 10e-6)

    def test_custom_parameters(self, design):
        """Test with custom parameters."""
        coupler = design.add_component(
            CapacitiveCoupler,
            "C1",
            finger_count=7,
            finger_length="100um",
            finger_width="12um",
            finger_gap="8um",
        )

        assert coupler.finger_count == 7
        assert np.isclose(coupler.finger_length, 100e-6)
        assert np.isclose(coupler.finger_width, 12e-6)
        assert np.isclose(coupler.finger_gap, 8e-6)


class TestCapacitiveCouplerGeometry:
    """Test coupler geometry."""

    def test_geometry_created(self, design):
        """Test that geometry is created."""
        design.add_component(CapacitiveCoupler, "C1")

        assert len(design.geometry) > 0

        base_metal = design.geometry.polygons[design.geometry.polygons["layer"] == "base_metal"]
        # Should have fingers + pads
        assert len(base_metal) >= 10  # 2*5 fingers + 2 pads


class TestCapacitiveCouplerPorts:
    """Test coupler ports."""

    def test_two_ports_created(self, design):
        """Test that two ports are created."""
        coupler = design.add_component(CapacitiveCoupler, "C1")

        assert len(coupler.ports) == 2
        assert "port1" in coupler.ports
        assert "port2" in coupler.ports

    def test_port_directions(self, design):
        """Test port directions."""
        coupler = design.add_component(CapacitiveCoupler, "C1")

        port1 = coupler.ports.get("port1")
        port2 = coupler.ports.get("port2")

        assert port1["direction"] == 180  # Left
        assert port2["direction"] == 0  # Right


class TestCapacitanceEstimation:
    """Test capacitance estimation."""

    def test_capacitance_estimate(self, design):
        """Test capacitance estimation method."""
        coupler = design.add_component(CapacitiveCoupler, "C1", finger_count=5)

        cap = coupler.estimate_capacitance()

        # Should be in femtofarad range (1e-15)
        assert 1e-17 < cap < 1e-13

    def test_more_fingers_more_capacitance(self, design):
        """Test that more fingers give more capacitance."""
        c1 = design.add_component(CapacitiveCoupler, "C1", finger_count=3)
        c2 = design.add_component(CapacitiveCoupler, "C2", finger_count=7)

        cap1 = c1.estimate_capacitance()
        cap2 = c2.estimate_capacitance()

        assert cap2 > cap1
