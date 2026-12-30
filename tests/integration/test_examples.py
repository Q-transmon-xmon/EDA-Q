"""Run introductory user scripts with base dependencies and isolated outputs."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import gdstk
import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "script,expected",
    [
        ("01_quick_start.py", ["my_first_qubit.pkl"]),
        ("02_two_qubit_chip.py", ["two_qubit_chip.pkl"]),
        ("03_readout_chain.py", ["single_qubit_readout.pkl"]),
        ("04_visualization.py", ["visualization_demo.png", "visualization_demo.pdf"]),
        ("05_gds_export.py", ["gds_export_demo.gds"]),
        ("06_4qubit_chain.py", ["4qubit_chain.png", "4qubit_chain.pkl"]),
        ("07_component_gallery.py", ["component_gallery.png", "component_gallery.pdf"]),
    ],
)
def test_introductory_example_runs_without_interaction(script, expected, tmp_path):
    environment = dict(
        os.environ,
        MPLBACKEND="Agg",
        MPLCONFIGDIR=str(tmp_path / "matplotlib"),
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(ROOT),
    )
    result = subprocess.run(
        [sys.executable, str(ROOT / "examples" / script)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    for name in expected:
        assert (tmp_path / name).stat().st_size > 0
    exported = list(tmp_path.glob("*.gds"))
    if script == "07_component_gallery.py":
        assert len(exported) == 9
    for path in exported:
        library = gdstk.read_gds(str(path))
        assert library.top_level() and any(cell.polygons for cell in library.top_level())


def test_hfss_example_reports_missing_optional_backend(tmp_path):
    if importlib.util.find_spec("pyaedt") is not None:
        pytest.skip("Do not launch an installed Ansys backend in the example smoke test")
    environment = dict(
        os.environ,
        MPLBACKEND="Agg",
        MPLCONFIGDIR=str(tmp_path / "matplotlib"),
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(ROOT),
    )
    result = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "08_hfss_simulation.py")],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pyaedt available: False" in result.stdout
