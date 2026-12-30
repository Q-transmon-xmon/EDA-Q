import hashlib
import os
import shutil
from pathlib import Path
from zipfile import ZipFile

import pytest

from edaq.core import Design
from edaq.pdk import flipchip_v1
from edaq.pdk.flipchip_v1 import FlipChipV1Provider, bundled_flipchip_v1
from edaq.pdk.qualification import qualify_process


@pytest.fixture(scope="module")
def provider():
    if os.environ.get("EDAQ_FLIPCHIP_V1_PDK"):
        yield FlipChipV1Provider()
    else:
        with bundled_flipchip_v1() as pdk:
            yield pdk


def test_snapshot_is_isolated_and_checked(monkeypatch, tmp_path):
    monkeypatch.setenv("EDAQ_FLIPCHIP_V1_PDK", str(tmp_path))
    with bundled_flipchip_v1() as pdk:
        assert pdk.technology.name == "Flip-Chip V1"
        assert pdk.root.exists() and pdk.root != tmp_path
        assert pdk.qualification()["reference36"]["signal_pads"] == 144
    assert not pdk.root.exists()
    damaged = tmp_path / "broken.zip"
    damaged.write_bytes(b"invalid")
    monkeypatch.setattr(flipchip_v1, "_BUNDLE", damaged)
    with pytest.raises(ValueError, match="checksum mismatch"), bundled_flipchip_v1():
        pytest.fail("Unexpected extraction")


def test_reference_model_is_distinct_from_platform_evidence(provider):
    profile = provider.technology
    assert profile.profile("resonator").width == pytest.approx(8e-6)
    assert profile.profile("drive").width == pytest.approx(15.5e-6)
    assert profile.effective_permittivity == provider.reference_parameters["effective_permittivity"]
    assert provider.process["electrical_model_relative_permittivity"] == pytest.approx(11.6883)
    result = provider.qualification()
    assert result["reference36"]["carrier_networks"] == 174
    assert not result["platform_confirmed"] and "substrate" in result["missing_evidence"]
    provenance = provider.provenance()
    assert (
        provenance["resources_sha256"]["reference/tunable36.zip"]
        == (provider.root / "reference/tunable36.sha256").read_text().strip()
    )
    assert (
        "qualified process deck"
        in qualify_process(Design("test", pdk=provider))["missing_evidence"]
    )


def test_batch_deck_reproduces_reference_screen(provider, tmp_path):
    pytest.importorskip("klayout.db")
    exe = os.environ.get("EDAQ_KLAYOUT_EXECUTABLE") or shutil.which("klayout")
    if not exe:
        pytest.skip("A KLayout batch executable is required")
    with ZipFile(provider.root / "reference/tunable36.zip") as archive:
        mask = Path(archive.extract("masks/qf36_tqtc_carrier.gds", tmp_path))
    result = provider.run_drc(mask, tmp_path / "carrier.lyrdb", die="carrier", executable=exe)
    assert not result["passed"] and not result["fabrication_released"]
    assert (
        result["categories"] == provider.qualification()["reference36"]["carrier_screening_markers"]
    )
    assert result["violations"] == 89


def test_bundled_readout_reference_and_review_documents(tmp_path):
    plugin = Path(__file__).resolve().parents[2] / "plugins/flipchip_v1"
    with ZipFile(plugin.parents[1] / "edaq/pdk/sc-chip-pdk-0.1.zip") as archive:
        archive.extractall(tmp_path)
    provider = FlipChipV1Provider(tmp_path / "sc-chip-pdk")
    for orientation in ("axial", "side"):
        for mode in ("direct", "filter"):
            name = f"{orientation}-{mode}"
            result = provider.readout_reference(name)
            assert result["orientation"] == orientation
            assert result["q36_design_rules"]["ordinary_slot_edge_gap_min_um"] == 50
            assert result["layout"]["ordinary_spacing_min_um"] == 52
            assert result["coupler_clearance"]["overlap_pairs"] == 0
            assert result["coupler_clearance"]["pair_checks"] == (
                4320 if mode == "filter" else 2160
            )
            assert len(result["geometry"]) == 36
            assert len(result["electrical"]) == 38
            assert not result["fabrication_released"]
            for filename, digest in result["reports_sha256"].items():
                data = (plugin / "readout-four" / name / filename).read_bytes()
                assert hashlib.sha256(data).hexdigest() == digest
    with pytest.raises(ValueError, match="Unknown Q36"):
        provider.readout_reference("side")
