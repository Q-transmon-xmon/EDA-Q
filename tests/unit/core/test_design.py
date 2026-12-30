"""Unit tests for Design class."""

from edaq.core.design import Design


class TestDesignInit:
    """Test Design initialization."""

    def test_default_init(self):
        """Test with default parameters."""
        design = Design()
        assert design.name == "quantum_chip"
        assert design.chip_size == (10e-3, 10e-3)
        assert len(design.components) == 0

    def test_custom_init(self):
        """Test with custom parameters."""
        design = Design(name="my_chip", chip_size=(5e-3, 5e-3), metadata={"project": "test"})
        assert design.name == "my_chip"
        assert design.chip_size == (5e-3, 5e-3)
        assert design.metadata["project"] == "test"


class TestVariables:
    """Test design variables."""

    def test_set_get_variable(self, design):
        """Test setting and getting variables."""
        design.set_variable("qubit_frequency", 5.0e9)
        assert design.get_variable("qubit_frequency") == 5.0e9

    def test_get_nonexistent_variable_returns_default(self, design):
        """Test getting nonexistent variable."""
        assert design.get_variable("nonexistent", default=42) == 42
