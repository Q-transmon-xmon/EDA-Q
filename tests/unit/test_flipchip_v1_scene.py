import hashlib
import json
from zipfile import ZipFile

import numpy as np
import pytest

from edaq.renderers.flipchip_v1_scene import build_flipchip_v1_scene

db = pytest.importorskip("klayout.db")


def _make_delivery(tmp_path, *, nested=False, corrupt=False, transform=None):
    card = {
        "base_metal_thickness_nm": 200,
        "substrate_thickness_um": 650,
        "chip_gap_um": 10,
        "mask_layers": {
            "qubit_base_clearance": "1/0",
            "carrier_base_clearance": "1/0",
            "junction": "2/0",
            "junction_patch": "4/0",
            "qubit_ubm": "148/1",
            "qubit_bump": "149/1",
            "carrier_ubm": "20/2",
            "carrier_bump": "21/2",
        },
        "airbridge": {"bridge_layer": "22/2", "contact_layer": "22/3"},
    }
    if transform is not None:
        card["coordinate_system"] = {"carrier_mask_to_assembly": transform}
    if nested:
        card["airbridge"] = {"retained_bridge_metal_layer": "22/2", "contact_window_layer": "22/3"}
    payload = {"layout-data/process-request.json": json.dumps({"profile": card}).encode()}
    for die, bump, sign in [("qubit", 149, 1), ("carrier", 21, -1)]:
        lyt = db.Layout()
        lyt.dbu = 0.001
        top = lyt.create_cell(die)
        box = db.Box(-100000, -50000, 100000, 50000)
        if nested:
            frame = db.Region(box) - db.Region(box.enlarged(-2000))
            top.shapes(lyt.layer(100, 0)).insert(frame)
        else:
            top.shapes(lyt.layer(100, 0)).insert(box)
        top.shapes(lyt.layer(1, 0)).insert(db.Box(-5000, -5000, 5000, 5000))
        top.shapes(lyt.layer(bump, 1 if die == "qubit" else 2)).insert(
            db.Box(27000 * sign, 7000, 33000 * sign, 13000)
        )
        p = tmp_path / f"{die}.oas"
        lyt.write(str(p))
        payload[f"masks/{p.name}"] = p.read_bytes()
    sums = "".join(
        f"{hashlib.sha256(blob).hexdigest()}  {name}\n" for name, blob in payload.items()
    )
    path = tmp_path / "delivery.zip"
    prefix = "handoff/" if nested else ""
    with ZipFile(path, "w") as archive:
        for name, blob in payload.items():
            archive.writestr(
                prefix + name, b"modified" if corrupt and name.endswith("carrier.oas") else blob
            )
        archive.writestr(prefix + "SHA256SUMS.txt", sums)
    return path


@pytest.mark.parametrize("nested", [False, True])
def test_scene_reconstructs_negative_metal_and_mirrors_once(tmp_path, nested):
    scene = build_flipchip_v1_scene(_make_delivery(tmp_path, nested=nested))
    assert scene["handoff"] and scene["schematic"] and not scene["fabrication_released"]
    assert scene["chip_gap_um"] == 10 and len(scene["process_revision"]) == 64
    for die, film_z, substrate_z in [
        ("carrier", [0, 0.2], [-650, 0]),
        ("quantum", [9.8, 10], [10, 660]),
    ]:
        rows = {r["role"]: r for r in scene["layers"] if r["die"] == die}
        assert rows["substrate"]["z_um"] == substrate_z
        assert rows["blanket"]["stage"] == rows["blanket"]["last_stage"] == 1
        assert rows["blanket"]["mask"] is None
        metal = rows["base_metal"]
        assert metal["z_um"] == film_z
        tris = metal["vertices"][metal["faces"]]
        caps = tris[np.all(tris[:, :, 2] == film_z[1], axis=1)]
        assert np.cross(caps[:, 1] - caps[:, 0], caps[:, 2] - caps[:, 0])[:, 2].sum() / 2 == 19900
        bump = rows["bump"]
        assert bump["z_um"] is None and bump["stage"] == 5
        np.testing.assert_allclose(bump["vertices"][:, :2].mean(axis=0), [30, 10])


def test_rejects_changed_mask_and_different_transform(tmp_path):
    with pytest.raises(ValueError, match="checksum mismatch"):
        build_flipchip_v1_scene(_make_delivery(tmp_path, corrupt=True))
    with pytest.raises(ValueError, match="transform"):
        build_flipchip_v1_scene(_make_delivery(tmp_path, transform="identity"))
