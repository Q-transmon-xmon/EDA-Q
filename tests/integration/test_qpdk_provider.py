"""Exercise the built-in QPDK catalog and its local DRC contract."""

import os
import shutil

import pytest

from edaq.core import Design
from edaq.devices.qpdk_component import qpdk_component_library
from edaq.pdk.qpdk import QPDKProvider, export_qpdk_layout, run_qpdk_drc


def test_native_qpdk_factories_and_hierarchical_readback(tmp_path):
    native = pytest.importorskip("qpdk")
    import gdsfactory as gf
    import klayout.db as kdb
    from gdsfactory import pdk

    provider = QPDKProvider()
    library = qpdk_component_library(provider)
    assert set(library.devices) == set(native.PDK.cells)
    assert set(provider.catalog.cross_sections) == set(native.PDK.cross_sections)
    assert all(path.is_file() for path in provider.process_files.values())
    assert {"layers.yaml", "klayout/tech.lyt"} <= provider.provenance()["resources_sha256"].keys()

    outside = gf.gpdk.get_generic_pdk()
    outside.activate()
    for identifier, model in library.devices.items():
        design = Design(identifier, pdk=provider)
        options = {}
        if identifier == "transform_component":
            options = {"component": "straight", "transform": [1, 30, False, 10, 30]}
        component = model.create(design, "cell", native_options=options, rotation=13)
        if identifier == "straight_all_angle":
            assert component.get_terminal("o2").direction == pytest.approx(13)
        if identifier == "xmon_transmon":
            assert component.metadata["native_ports"]["junction"]["native_type"] == "placement"
            assert "junction" not in component.terminals
        for extension in ("gds", "oas"):
            output = export_qpdk_layout(design, tmp_path / f"{identifier}.{extension}")
            layout = kdb.Layout()
            layout.read(str(output))
            top = layout.cell("QPDK_MAIN")
            assert top is not None, identifier
            if identifier not in {"open", "short"}:
                assert not top.bbox().empty(), identifier
        assert pdk.get_active_pdk() is outside


def test_qpdk_drc_accepts_clean_and_detects_small_rectangles(tmp_path):
    kdb = pytest.importorskip("klayout.db")
    klayout = os.environ.get("EDAQ_KLAYOUT_EXECUTABLE") or shutil.which("klayout")
    if not klayout:
        pytest.skip("KLayout executable is required for the batch DRC test")

    layout = kdb.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("chip")
    etched = top.shapes(layout.layer(1, 1))
    etched.insert(kdb.Box(0, 0, 100_000, 4_000))
    source, report = tmp_path / "chip.oas", tmp_path / "chip.lyrdb"
    options = {"cell": "chip", "size_m": (1e-3, 1e-3)}
    layout.write(str(source))
    clean = run_qpdk_drc(source, report, executable=klayout, **options)
    assert clean["passed"] and clean["violations"] == 0 and report.is_file()

    etched.insert(kdb.Box(0, 30_000, 100_000, 31_000))
    top.shapes(layout.layer(20, 0)).insert(kdb.Box(0, 60_000, 1_000, 60_060))
    layout.write(str(source))
    failed = run_qpdk_drc(source, report, executable=klayout, **options)
    assert failed["status"] == "violations" and report.is_file()
    assert failed["categories"] == {"JJ.W.1": 1, "M1.S.1": 1}

    error = run_qpdk_drc(source, report, executable=tmp_path / "missing.exe", **options)
    assert error["status"] == "backend_error" and not report.exists()
