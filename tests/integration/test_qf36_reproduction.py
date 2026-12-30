"""Physical regression gates for the current TQTC, including broken examples."""

import logging
from pathlib import Path

import pytest

pytest.importorskip("klayout.db", reason="Install edaq[qfoundry] for the PDK integration")

from edaq.pdk.qfoundry import box, pdk_root, to_shapely
from edaq.qf36 import build_qf36, export_qf36
from edaq.qf36_validation import validate_qf36


@pytest.fixture(scope="module")
def qf36():
    try:
        pdk_root()
    except FileNotFoundError:
        pytest.skip("Supplied QFoundry PDK is unavailable")
    logging.disable(logging.CRITICAL)
    return build_qf36()


def test_complete_current_architecture(qf36):
    assert len(qf36.components) == 270
    assert len(qf36.connectivity.nets) == 174
    assert len(qf36.connectivity.capacitive_links) == 120
    assert len(qf36.connectivity.field_links) == 204
    assert qf36.connectivity.validate() == []
    assert qf36.get_component("Q00").get_terminal("drive").chip == "quantum"
    assert qf36.get_component("CV00").get_terminal("qubit_A").node == "CV00.B"
    assert qf36.get_component("CV00").get_terminal("qubit_B").node == "CV00.A"
    assert all(
        ep.component == name for name, net in qf36.connectivity.nets.items() for ep in net.endpoints
    )


def test_full_physical_review(qf36):
    report = validate_qf36(qf36)
    assert report["geometry_passed"], [c for c in report["checks"] if not c["passed"]]
    overlap = next(c for c in report["checks"] if c["name"] == "all_signal_pairs_no_overlap")
    assert overlap["evidence"] == dict(pairs_checked=15051, conflicts=[])


def test_export_roundtrip_resolved_masks(qf36, tmp_path):
    import json

    paths = export_qf36(qf36, tmp_path)
    report = json.loads(Path(paths["verification"]).read_text())
    assert report["geometry_passed"], [c for c in report["checks"] if not c["passed"]]
    assert report["fabrication_released"] is False
    assert len(Path(paths["package_ports"]).read_text().splitlines()) == 145


def test_cross_category_short_is_rejected(qf36):
    rows = qf36.geometry.polygons.copy()
    try:
        # Connect a drive core through the resonator band, on the same die.
        drive = qf36.get_component("Q00_XY")
        x, y = drive.get_terminal("end").position
        drive.add_geometry(
            to_shapely(box(x * 1e6 - 8, y * 1e6 - 10, x * 1e6 + 8, y * 1e6 + 1100)), "base_metal"
        )
        report = validate_qf36(qf36)
        overlap = next(c for c in report["checks"] if c["name"] == "all_signal_pairs_no_overlap")
        assert not overlap["passed"]
        assert any(
            "Q00_XY" in pair and "Q00_R" in pair for pair in overlap["evidence"]["conflicts"]
        )
    finally:
        qf36.geometry.polygons = rows


def test_missing_patch_is_rejected(qf36):
    rows = qf36.geometry.polygons.copy()
    try:
        index = rows[(rows.component_name == "Q00") & (rows.layer == "patch")].index[0]
        qf36.geometry.polygons = rows.drop(index)
        report = validate_qf36(qf36)
        contacts = next(
            c for c in report["checks"] if c["name"] == "all_squid_electrode_patch_island_contacts"
        )
        assert not contacts["passed"]
    finally:
        qf36.geometry.polygons = rows


def test_tangent_bend_fits_and_is_not_silently_shrunk():
    import math

    from edaq.elements.qf36_geometry import rounded_path

    path = rounded_path([(0, 0), (1000, 0), (2000, 1000)], 50)
    tangent = 50 * math.tan(math.pi / 8)
    assert path[1][0] == pytest.approx(1000 - tangent)
    with pytest.raises(ValueError, match="does not fit"):
        rounded_path([(0, 0), (10, 0), (10, 10)], 50)
