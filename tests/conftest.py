"""pytest configuration and shared fixtures."""

from pathlib import Path

import pytest

from edaq.core.design import Design


@pytest.fixture
def design():
    """Create empty design."""
    return Design(name="test_chip", chip_size=(5e-3, 5e-3))


@pytest.fixture
def temp_output_dir(tmp_path):
    """Temporary output directory."""
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    return output_dir


@pytest.fixture
def golden_gds_dir():
    """Reference GDS file directory."""
    return Path(__file__).parent / "regression" / "golden_gds"
