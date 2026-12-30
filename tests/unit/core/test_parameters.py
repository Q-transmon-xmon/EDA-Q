"""Unit tests for parameter system."""

import numpy as np
import pytest

from edaq.core.parameters import Param, format_value, parse_value


class TestParam:
    """Test Param class."""

    def test_length_param_string_parsing(self):
        """Test length parameter with string units."""
        param = Param("Length", "Test length", default="400um")

        # Parse string with units
        value = param.parse("500um")
        assert np.isclose(value, 500e-6)

        # Parse different units
        value = param.parse("0.5mm")
        assert np.isclose(value, 500e-6)

        value = param.parse("500000nm")
        assert np.isclose(value, 500e-6)

    def test_angle_param(self):
        """Test angle parameter."""
        param = Param("Angle", "Test angle", default="0deg")

        value = param.parse("45deg")
        assert np.isclose(value, 45.0)

        value = param.parse("90deg")
        assert np.isclose(value, 90.0)

    def test_boolean_param(self):
        """Test boolean parameter."""
        param = Param("Boolean", "Test bool", default=False)

        assert param.parse(True) is True
        assert param.parse(False) is False
        assert param.parse(1) is True
        assert param.parse(0) is False

    def test_integer_param_with_bounds(self):
        """Test integer parameter with bounds."""
        param = Param("Integer", "Test int", default=5, bounds=(1, 10))

        assert param.parse(5) == 5
        assert param.parse(1) == 1
        assert param.parse(10) == 10

        with pytest.raises(ValueError):
            param.parse(0)  # Below min

        with pytest.raises(ValueError):
            param.parse(11)  # Above max


class TestParseValue:
    """Test parse_value utility function."""

    def test_parse_length(self):
        """Test parsing length values."""
        assert np.isclose(parse_value("30um", "m"), 30e-6)
        assert np.isclose(parse_value("1mm", "um"), 1000.0)
        assert np.isclose(parse_value(1e-3, "m"), 1e-3)


class TestFormatValue:
    """Test format_value utility function."""

    def test_format_length(self):
        """Test formatting length values."""
        formatted = format_value(30e-6, "um")
        assert "30" in formatted
        assert "um" in formatted.replace("μ", "u")  # Handle unicode
