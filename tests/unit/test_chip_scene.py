import json
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("klayout.db")
pytest.importorskip("PySide6")

from edaq.desktop._document import make_project  # noqa: E402
from edaq.pdk.qualification import ProcessEvidence  # noqa: E402
from edaq.renderers.chip_scene import build_chip_scene  # noqa: E402


@pytest.fixture(scope="module")
def design():
    return make_project().make_design("reference")


def test_compiled_scene_agrees_with_physical_metal(design):
    from edaq.pdk.qfoundry import DBU
    from edaq.verification import resolved_masks

    scene = build_chip_scene(design)
    assert json.dumps(scene, allow_nan=False)
    assert scene["schematic"] and scene["units"] == "µm" and not scene["omitted"]
    assert scene["scene_revision"] == design._layout_revision
    masks = resolved_masks(design)
    acc = dict(quantum=0.0, carrier=0.0)
    for row in scene["layers"]:
        if row["role"] == "substrate":
            # Device surfaces face into the inter-die gap.
            if row["die"] == "quantum":
                assert row["z_um"][0] == 40
            else:
                assert row["z_um"][1] == 0
            continue
        assert row["mask"] == "31/2"
        triangles = np.asarray(row["vertices"])[np.asarray(row["faces"])]
        a, b = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
        cap = np.all(triangles[:, :, 2] == row["z_um"][1], axis=1)
        acc[row["die"]] += np.cross(a[cap], b[cap])[:, 2].sum() / 2
        if row["role"] == "base_metal":
            assert row["owners"][-1][0] == len(row["faces"])
            for end, name in row["owners"]:
                assert end > 0 and design.components[name].chip == row["die"]
    for die in masks:
        # Sum of the cap triangles must equal physical metal, with the etched slots absent.
        assert acc[die] == pytest.approx(masks[die]["metal"].area() * DBU**2, abs=0.1)


def test_asymmetric_origin_and_explicit_process_heights(design):
    evidence = ProcessEvidence(
        source="fixture process v1",
        materials={"Si": {"kind": "dielectric"}, "Al": {"kind": "conductor"}},
        stackup=(
            dict(
                chip="carrier",
                material="Si",
                semantic_layer=None,
                thickness_m=200e-6,
                z_m=-200e-6,
                origin_m=(100e-6, -400e-6),
            ),
            dict(
                chip="carrier",
                material="Al",
                semantic_layer="base_metal",
                z_m=0.0,
                thickness_m=100e-9,
                origin_m=(100e-6, -400e-6),
            ),
        ),
    )
    scene = build_chip_scene(design, evidence)
    assert scene["process_revision"] == evidence.revision and not scene["schematic"]
    assert set(scene["omitted"]) == {"quantum.base_metal", "quantum.ground", "quantum.substrate"}
    substrate = scene["layers"][0]
    xy = np.asarray(substrate["vertices"])[:, :2]
    np.testing.assert_allclose((xy.max(axis=0) + xy.min(axis=0)) / 2, [100, -400])
    assert substrate["z_um"] == [-200, 0]
    assert scene["layers"][1]["z_um"] == [0, 0.1]


def test_rejects_uncompiled_and_ambiguous_process_stack(design):
    with pytest.raises(ValueError, match="compiled"):
        build_chip_scene(SimpleNamespace(pdk=None, chips={}))
    row = dict(chip="carrier", material="Al", semantic_layer="base_metal", z_m=0, thickness_m=1e-7)
    with pytest.raises(ValueError, match="one physical interval"):
        build_chip_scene(design, ProcessEvidence((row, row), {"Al": {}}, source="fixture"))
