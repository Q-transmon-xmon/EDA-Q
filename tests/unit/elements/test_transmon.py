"""Unit tests for Transmon qubit component."""

import numpy as np

from edaq.elements.qubits.transmon import Transmon


class TestTransmonCreation:
    """Test Transmon component creation."""

    def test_default_parameters(self, design):
        """Test with default parameters."""
        q1 = design.add_component(Transmon, "Q1")

        # Check defaults (converted to SI units)
        assert np.isclose(q1.pad_width, 455e-6)
        assert np.isclose(q1.pad_height, 200e-6)
        assert np.isclose(q1.pad_gap, 30e-6)
        assert np.isclose(q1.jj_width, 200e-9)

    def test_custom_parameters(self, design):
        """Test with custom parameters."""
        q1 = design.add_component(
            Transmon,
            "Q1",
            pad_width="400um",
            pad_height="180um",
            pad_gap="25um",
            jj_width="150nm",
            pos_x="1mm",
            pos_y="2mm",
        )

        assert np.isclose(q1.pad_width, 400e-6)
        assert np.isclose(q1.pad_height, 180e-6)
        assert np.isclose(q1.pad_gap, 25e-6)
        assert np.isclose(q1.jj_width, 150e-9)
        assert np.isclose(q1.pos_x, 1e-3)
        assert np.isclose(q1.pos_y, 2e-3)

    def test_string_units_parsing(self, design):
        """Test various string unit formats."""
        # Different units should convert correctly
        q1 = design.add_component(Transmon, "Q1", pad_width="0.5mm")
        assert np.isclose(q1.pad_width, 500e-6)

        q2 = design.add_component(Transmon, "Q2", pad_width="500000nm")
        assert np.isclose(q2.pad_width, 500e-6)


class TestTransmonGeometry:
    """Test Transmon geometry generation."""

    def test_geometry_created(self, design):
        """Test that geometry is generated."""
        design.add_component(Transmon, "Q1")

        # Should have multiple geometry entries
        assert len(design.geometry) > 0

        # Should have base_metal layer
        base_metal_geoms = design.geometry.polygons[
            design.geometry.polygons["layer"] == "base_metal"
        ]
        assert len(base_metal_geoms) >= 2  # At least 2 pads

    def test_junction_layer(self, design):
        """Test junction geometry.

        The Manhattan junction is built from two fingers (one per pad), so
        the junction layer holds two polygons after MultiPolygon explosion.
        """
        design.add_component(Transmon, "Q1")

        junction_geoms = design.geometry.polygons[design.geometry.polygons["layer"] == "junction"]
        assert len(junction_geoms) == 2

    def test_ground_cutout(self, design):
        """Test ground plane cutout."""
        design.add_component(Transmon, "Q1")

        subtraction_geoms = design.geometry.polygons[design.geometry.polygons["subtract"].eq(True)]
        assert len(subtraction_geoms) >= 1

    def test_coupling_pads_enabled(self, design):
        """Test coupling pads when neighbors are specified."""
        design.add_component(Transmon, "Q1", neighbors=["N", "E", "S", "W"])

        base_metal_geoms = design.geometry.polygons[
            design.geometry.polygons["layer"] == "base_metal"
        ]
        # 2 main pads + 4 coupling pads = 6
        assert len(base_metal_geoms) >= 6

    def test_coupling_pads_disabled(self, design):
        """Test coupling pads when no neighbors."""
        design.add_component(Transmon, "Q1", neighbors=[])

        base_metal_geoms = design.geometry.polygons[
            (design.geometry.polygons["layer"] == "base_metal")
            & (design.geometry.polygons["subtract"].eq(False))
        ]
        # Only 2 main pads
        assert len(base_metal_geoms) == 2


class TestTransmonPorts:
    """Test Transmon port definitions."""

    def test_basic_ports_exist(self, design):
        """Test that basic ports are created."""
        q1 = design.add_component(Transmon, "Q1")

        assert "readout" in q1.ports
        assert "control_N" in q1.ports
        assert "control_S" in q1.ports

    def test_readout_port_direction(self, design):
        """Test readout port direction (East side, pointing right)."""
        q1 = design.add_component(Transmon, "Q1")

        readout_port = q1.ports.get("readout")
        assert readout_port["direction"] == 0  # Pointing right (+X)

    def test_control_ports_direction(self, design):
        """Test control port directions (top and bottom)."""
        q1 = design.add_component(Transmon, "Q1")

        control_n = q1.ports.get("control_N")
        assert control_n["direction"] == 90  # Pointing up

        control_s = q1.ports.get("control_S")
        assert control_s["direction"] == 270  # Pointing down

    def test_coupling_ports_when_enabled(self, design):
        """Test coupling ports are created when neighbors specified."""
        q1 = design.add_component(Transmon, "Q1", neighbors=["N", "E"])

        # TODO: Once directional neighbor parsing is implemented, this should be:
        # assert 'coupler_N' in q1.ports
        # assert 'coupler_E' in q1.ports
        # assert 'coupler_S' not in q1.ports
        # assert 'coupler_W' not in q1.ports

        # For now, any non-empty neighbors list creates all coupling pads
        assert "coupler_N" in q1.ports
        assert "coupler_E" in q1.ports

    def test_port_cpw_parameters(self, design):
        """Test that ports have CPW parameters."""
        q1 = design.add_component(Transmon, "Q1", cpw_width="12um", cpw_gap="8um")

        readout_port = q1.ports.get("readout")
        assert readout_port["width"] == 12e-6
        assert readout_port["gap"] == 8e-6


class TestTransmonRefpoints:
    """Test Transmon reference points."""

    def test_refpoints_created(self, design):
        """Test that reference points are created."""
        q1 = design.add_component(Transmon, "Q1")

        assert "origin" in q1.refpoints
        assert "junction" in q1.refpoints
        assert "pad_bottom_center" in q1.refpoints
        assert "pad_top_center" in q1.refpoints
        assert "readout_connection" in q1.refpoints

    def test_refpoint_positions(self, design):
        """Test reference point positions."""
        q1 = design.add_component(Transmon, "Q1", pos_x="1mm", pos_y="2mm")

        origin = q1.refpoints["origin"]
        assert np.isclose(origin[0], 1e-3)
        assert np.isclose(origin[1], 2e-3)


class TestTransmonBoundingBox:
    """Test Transmon bounding box."""

    def test_bounding_box(self, design):
        """Test bounding box calculation."""
        q1 = design.add_component(
            Transmon,
            "Q1",
            pos_x="0mm",
            pos_y="0mm",
            pad_width="400um",
            pad_height="200um",
            pad_gap="30um",
            neighbors=[],
        )

        bbox = q1.get_bounding_box()
        min_x, min_y, max_x, max_y = bbox

        # Bounding box should encompass all geometry
        assert min_x < 0
        assert max_x > 0
        assert min_y < 0
        assert max_y > 0

        # Vertical orientation: cutout is (w + 2*margin) wide and
        # (2*h + g + 2*margin) tall.
        expected_width = 400e-6 + 2 * 20e-6  # 440 um
        expected_height = 2 * 200e-6 + 30e-6 + 2 * 20e-6  # 470 um
        width = max_x - min_x
        height = max_y - min_y
        assert np.isclose(width, expected_width, rtol=1e-9, atol=1e-12)
        assert np.isclose(height, expected_height, rtol=1e-9, atol=1e-12)

        # The cutout must actually enclose the metal, never clip it.
        metal = design.geometry.polygons[
            (design.geometry.polygons["component_name"] == "Q1")
            & (design.geometry.polygons["subtract"].eq(False))
        ]
        metal_bounds = np.array([g.bounds for g in metal["geometry"]])
        assert metal_bounds[:, 0].min() >= min_x
        assert metal_bounds[:, 1].min() >= min_y
        assert metal_bounds[:, 2].max() <= max_x
        assert metal_bounds[:, 3].max() <= max_y


class TestTransmonParameterUpdate:
    """Test parameter updating."""

    def test_update_parameters_rebuilds(self, design):
        """Test that updating parameters triggers rebuild."""
        q1 = design.add_component(Transmon, "Q1", pad_width="400um")

        original_width = q1.pad_width
        assert np.isclose(original_width, 400e-6)

        # Update parameter
        q1.update_options(pad_width="500um")

        # Should be updated
        assert np.isclose(q1.pad_width, 500e-6)
        assert q1.pad_width != original_width


class TestTransmonMultipleInstances:
    """Test multiple Transmon instances."""

    def test_multiple_qubits_in_design(self, design):
        """Test adding multiple qubits."""
        q1 = design.add_component(Transmon, "Q1", pos_x="-1mm", pos_y="0mm")
        q2 = design.add_component(Transmon, "Q2", pos_x="1mm", pos_y="0mm")
        q3 = design.add_component(Transmon, "Q3", pos_x="0mm", pos_y="2mm")

        assert len(design.components) == 3
        assert "Q1" in design.components
        assert "Q2" in design.components
        assert "Q3" in design.components

        # Each should have unique ID
        assert q1.id != q2.id
        assert q2.id != q3.id
        assert q1.id != q3.id

    def test_different_parameters_per_qubit(self, design):
        """Test that each qubit can have different parameters."""
        q1 = design.add_component(Transmon, "Q1", pad_width="400um")
        q2 = design.add_component(Transmon, "Q2", pad_width="500um")

        assert np.isclose(q1.pad_width, 400e-6)
        assert np.isclose(q2.pad_width, 500e-6)
