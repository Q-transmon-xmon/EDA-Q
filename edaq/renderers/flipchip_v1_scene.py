"""Read-only 3D review of a Flip-Chip V1 flip-chip handoff."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from edaq.pdk.flipchip_v1 import bundled_flipchip_v1

from .chip_scene import _mesh

_CARD = "layout-data/process-request.json"
_MAX_MASK = 128 << 20


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _member(archive, name, limit):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError(f"Oversized review input: {name}")
    return archive.read(info)


def _inputs(archive):
    names = archive.namelist()
    cards = [name for name in names if name == _CARD or name.endswith("/" + _CARD)]
    if len(cards) != 1 or len(set(names)) != len(names):
        raise ValueError(
            "Expected a single Flip-Chip V1 delivery with an unambiguous process request"
        )
    prefix = cards[0][: -len(_CARD)]
    checksum = _member(archive, prefix + "SHA256SUMS.txt", 2 << 20).decode("utf-8-sig")
    hashes = {}
    for line in checksum.splitlines():
        if line.strip():
            digest, name = line.strip().split(maxsplit=1)
            if not re.fullmatch(r"[0-9a-fA-F]{64}", digest) or name in hashes:
                raise ValueError("Invalid Flip-Chip V1 checksum list")
            hashes[name] = digest.lower()

    def verified(name, limit):
        data = _member(archive, prefix + name, limit)
        if hashes.get(name) != _digest(data):
            raise ValueError(f"Flip-Chip V1 checksum mismatch: {name}")
        return data

    request = json.loads(verified(_CARD, 1 << 20))
    card = request.get("profile", request)
    if (
        not {
            "mask_layers",
            "airbridge",
            "chip_gap_um",
            "substrate_thickness_um",
            "base_metal_thickness_nm",
        }
        <= card.keys()
    ):
        raise ValueError("The delivery does not include a Flip-Chip V1 mask and stack definition")
    masks = {}
    for die in ("qubit", "carrier"):
        for suffix in (".oas", ".gds"):
            # Both Q36 and Q64 ship single-die masks. Ignore the assembly export.
            candidates = [
                n[len(prefix) :]
                for n in names
                if n.startswith(prefix + "masks/")
                and PurePosixPath(n[len(prefix) :]).parent.as_posix() == "masks"
                and (PurePosixPath(n).name == die + suffix or n.endswith("_" + die + suffix))
            ]
            if candidates:
                break
        if len(candidates) != 1:
            raise ValueError(f"Expected one {die} exposure mask")
        name = candidates[0]
        masks[die] = (suffix, verified(name, _MAX_MASK), hashes[name])
    return card, hashes[_CARD], masks


def _positive(card, name):
    value = card[name]
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"Invalid nominal process dimension: {name}")
    return float(value)


def _region(layout, top, pair):
    import klayout.db as db

    if not re.fullmatch(r"\d+/\d+", pair):
        raise ValueError(f"Invalid mask layer: {pair}")
    index = layout.find_layer(*(int(v) for v in pair.split("/")))
    return db.Region() if index is None else db.Region(top.begin_shapes_rec(index)).merged()


def _mask_mesh(region, z, dbu, planar):
    import numpy as np

    try:
        from mapbox_earcut import triangulate_float64
    except ImportError:
        vertices, faces, _ = _mesh([(None, region)], *z, (0, 0), dbu, planar=planar)
        return np.asarray(vertices, dtype=np.float64), np.asarray(faces, dtype=np.int32)

    vertices, faces, offset = [], [], 0
    for polygon in region.each():
        rings = [
            polygon.each_point_hull(),
            *(polygon.each_point_hole(i) for i in range(polygon.holes())),
        ]
        rings = [np.array([(p.x, p.y) for p in ring], dtype=np.float64) for ring in rings]
        # KLayout hulls are clockwise. Orient the hull CCW and holes CW for side walls.
        rings = [ring[::-1] for ring in rings]
        ends = np.cumsum([len(ring) for ring in rings], dtype=np.uint32)
        xy = np.concatenate(rings)
        cap = triangulate_float64(xy, ends).astype(np.int32).reshape(-1, 3)
        a, b, c = xy[cap].transpose((1, 0, 2))
        signed = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (
            c[:, 0] - a[:, 0]
        )
        if not math.isclose(
            float(np.abs(signed).sum()) / 2, polygon.area(), rel_tol=1e-9, abs_tol=1
        ):
            # Fall back on geometry with degeneracies the fast triangulator could not resolve.
            import klayout.db as db

            pts, cells, _ = _mesh([(None, db.Region(polygon))], *z, (0, 0), dbu, planar=planar)
            pts, cells = np.asarray(pts, dtype=np.float64), np.asarray(cells, dtype=np.int32)
        else:
            cap = cap[signed != 0]
            reverse = signed[signed != 0] < 0
            cap[reverse] = cap[reverse, ::-1]
            count = len(xy)
            pts = np.empty((count if planar else 2 * count, 3), dtype=np.float64)
            pts[:count, :2] = xy * dbu
            pts[:count, 2] = z[0]
            if planar:
                cells = cap
            else:
                pts[count:, :2] = pts[:count, :2]
                pts[count:, 2] = z[1]
                a = np.arange(count, dtype=np.int32)
                b = a + 1
                b[ends - 1] = np.r_[0, ends[:-1]]
                walls = np.column_stack((a, b, b + count, a, b + count, a + count)).reshape(-1, 3)
                cells = np.concatenate((cap[:, ::-1], cap + count, walls))
        if len(cells):
            vertices.append(pts)
            faces.append(cells + offset)
            offset += len(pts)
    if not vertices:
        return np.empty((0, 3)), np.empty((0, 3), dtype=np.int32)
    return np.concatenate(vertices), np.concatenate(faces)


def _die_layers(path, card, die):
    import klayout.db as db

    layout = db.Layout()
    layout.read(str(path))
    if len(layout.top_cells()) != 1 or not math.isfinite(layout.dbu) or layout.dbu <= 0:
        raise ValueError(f"Invalid {die} exposure mask")
    top = layout.top_cell()
    outline = _region(layout, top, "100/0")
    if outline.is_empty():
        raise ValueError(f"Missing {die} outline on 100/0")
    if outline.count() == 1:
        frame = next(outline.each())
        if frame.holes() and db.Polygon(list(frame.each_point_hull())).is_box():
            # The dicing profile draws a rectangular frame, not a filled die polygon.
            outline = db.Region(frame.bbox())
    mask = card["mask_layers"]
    etch_layer = mask[f"{die}_base_clearance"]
    etch = _region(layout, top, etch_layer)
    if etch.is_empty() or (outline - etch).is_empty():
        raise ValueError(f"Missing base etch or retained metal for {die}")
    gap, thickness = (_positive(card, key) for key in ("chip_gap_um", "substrate_thickness_um"))
    film = _positive(card, "base_metal_thickness_nm") / 1000
    quantum = die == "qubit"
    side = "quantum" if quantum else "carrier"
    surface = gap if quantum else 0.0
    inward = -1 if quantum else 1
    # Single-die carrier exposure coordinates are mirrored once about Y.
    transform = db.Trans(db.Trans.M90) if not quantum else db.Trans()
    layers = []

    def add(role, region, pair, z, stage, *, planar=False, last_stage=None, material=""):
        if region.is_empty():
            return
        vertices, faces = _mask_mesh(region.transformed(transform), z, layout.dbu, planar)
        if not len(faces):
            return
        layers.append(
            {
                "die": side,
                "role": role,
                "material": material,
                "z_um": None if planar else z,
                "mask": pair,
                "vertices": vertices,
                "faces": faces,
                "owners": [],
                "stage": stage,
                "last_stage": last_stage,
            }
        )

    add("substrate", outline, "100/0", sorted((surface, surface - inward * thickness)), 0)
    metal_z = sorted((surface, surface + inward * film))
    add("blanket", outline, None, metal_z, 1, last_stage=1)
    add("base_metal", outline - etch, etch_layer, metal_z, 2)
    # These inputs contain XY artwork but have no confirmed physical thickness / height.
    # Small display-only separations keep coincident mask previews legible.
    bridge = card["airbridge"]
    contact = bridge.get("contact_window_layer", bridge.get("contact_layer"))
    span = bridge.get("retained_bridge_metal_layer", bridge.get("bridge_layer"))
    if not contact or not span:
        raise ValueError("The process request must identify bridge metal and contact masks")
    patterns = [
        ("junction", mask["junction"], 3),
        ("patch", mask["junction_patch"], 3),
        ("bridge_contact", contact, 4),
        ("bridge", span, 4),
        ("ubm", mask[f"{die}_ubm"], 5),
        ("bump", mask[f"{die}_bump"], 5),
    ]
    for index, (role, pair, stage) in enumerate(patterns, 1):
        z = surface + inward * (film + min(gap / 2 - film, 1.5) * index / 7)
        add(role, _region(layout, top, pair), pair, [z, z], stage, planar=True)
    return layers


def build_flipchip_v1_scene(delivery_zip=None):
    """Review checked single-die Flip-Chip V1 masks as an assembled 3D engineering preview.

    With no ZIP given, use the Q36 reference included in the installed package.
    Reads the embedded process request and checks hashes of consumed members.
    Substrates, base film and gap are nominal. Masks lacking physical Z data are
    drawn as planar artwork. The scene never represents fabrication approval.
    """
    bundled = delivery_zip is None
    if bundled:
        with bundled_flipchip_v1() as provider:
            with ZipFile(provider.root / "reference/tunable36.zip") as archive:
                card, revision, masks = _inputs(archive)
    else:
        path = Path(delivery_zip)
        with ZipFile(path) as archive:
            card, revision, masks = _inputs(archive)
    coordinate = card.get("coordinate_system", {}).get("carrier_mask_to_assembly")
    if coordinate not in (None, "x_assembly=-x_mask, y_assembly=y_mask"):
        raise ValueError("Unsupported Flip-Chip V1 carrier exposure transform")
    if _positive(card, "base_metal_thickness_nm") / 500 >= _positive(card, "chip_gap_um"):
        raise ValueError("The two nominal base films would overlap")
    layers = []
    with TemporaryDirectory(prefix="edaq-flipchip_v1-view-") as folder:
        for die, (suffix, data, _) in masks.items():
            mask = Path(folder) / (die + suffix)
            mask.write_bytes(data)
            layers.extend(_die_layers(mask, card, die))
    return {
        "units": "µm",
        "technology": "Flip-Chip V1 · sc-chip-pdk",
        "source": "Q36 reference" if bundled else path.name,
        "scene_revision": _digest((revision + "".join(row[2] for row in masks.values())).encode()),
        "process_revision": revision,
        "schematic": True,
        "layers": layers,
        "omitted": [],
        "handoff": True,
        "chip_gap_um": float(card["chip_gap_um"]),
        "platform_confirmed": bool(card.get("platform_confirmed", False)),
        "fabrication_released": False,
    }
