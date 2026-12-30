"""Render-ready surfaces from the same physical regions as compiled mask export."""

from __future__ import annotations

import math


def _stack(design, evidence):
    if evidence is None:
        provider = getattr(design.pdk, "process_evidence", None)
        evidence = provider(design) if callable(provider) else None
    if evidence is not None and evidence.stackup:
        if not evidence.source:
            raise ValueError("The physical stack needs a process evidence source")
        rows = []
        for row in evidence.stackup:
            chip = row["chip"]
            z, thickness = row["z_m"], row["thickness_m"]
            origin = tuple(row.get("origin_m", (0.0, 0.0)))
            if (
                chip not in design.chips
                or row["material"] not in evidence.materials
                or len(origin) != 2
                or not all(map(math.isfinite, (*origin, z, thickness, z + thickness)))
                or thickness <= 0
            ):
                raise ValueError("Invalid physical stack entry")
            for layer in (row["semantic_layer"], *row.get("additional_layers", ())):
                rows.append((chip, layer, row["material"], z, z + thickness, origin))
        bindings = [(chip, layer) for chip, layer, *_ in rows if layer is not None]
        if len(set(bindings)) != len(bindings):
            raise ValueError("A mask must map to one physical interval on each die")
        return rows, evidence.source, evidence.revision, False

    # Assembly XY is already resolved by the layout compiler. No second X mirror.
    # The quantum die faces down. The carrier faces up. Z defaults are illustrative.
    style = {
        "base_metal": (0, 0.2),
        "junction": (0.2, 0.3),
        "patch": (0.3, 0.5),
        "ubm": (0.2, 2),
        "bump": (2, 20),
    }
    rows = []
    for chip, direction, surface in (("carrier", 1, 0.0), ("quantum", -1, 40e-6)):
        info = design.chips[chip]
        thickness = info.get("thickness") or 500e-6
        if not math.isfinite(thickness) or thickness <= 0:
            raise ValueError("Invalid substrate thickness")
        origin = (0.0, 0.0)
        low, high = sorted((surface, surface - direction * thickness))
        rows.append((chip, None, info.get("material") or "", low, high, origin))
        for semantic, interval in style.items():
            low, high = sorted(surface + direction * value * 1e-6 for value in interval)
            rows.append((chip, semantic, "", low, high, origin))
    return rows, "EDA-Q schematic stack", None, True


def _mesh(region_groups, z0, z1, origin, dbu, *, planar=False):
    from shapely import constrained_delaunay_triangles
    from shapely.geometry import Polygon
    from shapely.geometry.polygon import orient

    vertices, faces, owners = [], [], []
    ox, oy = (round(v * 1e6, 9) for v in origin)
    for owner, region in region_groups:
        for poly in region.each():
            rings = [
                poly.each_point_hull(),
                *(poly.each_point_hole(i) for i in range(poly.holes())),
            ]
            shell, *holes = [[(p.x, p.y) for p in ring] for ring in rings]
            footprint = orient(Polygon(shell, holes))
            if footprint.is_empty or footprint.area == 0:
                continue
            lookup: dict[tuple[float, float], int] = {}

            def pair(xy, lookup=lookup):
                if xy not in lookup:
                    lookup[xy] = len(vertices)
                    x, y = xy
                    vertices.append((x * dbu + ox, y * dbu + oy, z0))
                    if not planar:
                        vertices.append((x * dbu + ox, y * dbu + oy, z1))
                return lookup[xy]

            for tri in constrained_delaunay_triangles(footprint).geoms:
                a, b, c = (pair(pt) for pt in tuple(orient(tri).exterior.coords)[:3])
                if planar:
                    faces.append((a, b, c))
                else:
                    faces.extend(((c, b, a), (a + 1, b + 1, c + 1)))
            if planar:
                continue
            for ring in (footprint.exterior, *footprint.interiors):
                xy = tuple(ring.coords)
                for p, q in zip(xy[:-1], xy[1:], strict=True):
                    a, b = pair(p), pair(q)
                    if a != b:
                        faces.extend(((a, b, b + 1), (a, b + 1, a + 1)))
        if owner and faces:
            owners.append((len(faces), owner))
    return vertices, faces, owners


def build_chip_scene(design, evidence=None):
    """Build a JSON-compatible µm mesh for an EDA-Q compiled dual-die design.

    Uses the integer-grid regions behind compiled export, including negative mask
    polarity and holes. Supply revisioned ProcessEvidence with explicit assembly
    Z positions for physical heights. Missing evidence produces a marked schematic.
    This visualization neither runs DRC nor qualifies a fabrication process.
    """
    import klayout.db as db

    from edaq.packaging import disk
    from edaq.pdk.qfoundry import DBU
    from edaq.verification import component_regions, resolved_masks

    if design.pdk is None or not {"quantum", "carrier"} <= design.chips.keys():
        raise ValueError("A compiled quantum/carrier design with a selected process is required")
    rows, source, revision, schematic = _stack(design, evidence)
    original = component_regions(design)
    masks = resolved_masks(design, original)
    tech = design.pdk.technology
    actual = {}
    for chip, mask in masks.items():
        groups = {key: [] for key in tech.layers}
        for component in design.components.values():
            if component.chip != chip:
                continue
            for semantic, mapping in tech.layers.items():
                if semantic != "base_metal" and mapping.polarity != "positive":
                    raise ValueError(f"Unsupported negative mask {chip}.{semantic}")
                region = original.get((component.name, semantic, False))
                if region is not None:
                    if semantic == "base_metal":
                        region = (region & mask["metal"]).merged()
                    if not region.is_empty():
                        groups[semantic].append((component.name, region))
        actual[chip, None] = [(None, mask["floor"])]
        for semantic, values in groups.items():
            if values:
                actual[chip, semantic] = values
        ground = mask["metal"] - mask["signals"]
        if not ground.is_empty():
            actual[chip, "ground"] = [(None, ground.merged())]
        policy = design.metadata.get("ground_bump_policy")
        if policy:
            for semantic in tech.bonding_layers.get(chip, {}):
                if semantic not in {"ubm", "bump"}:
                    continue
                diameter = policy["ubm_um" if semantic == "ubm" else "diameter_um"]
                region = db.Region()
                for x, y in design.metadata.get("ground_bumps_um", []):
                    region += disk(x, y, diameter)
                if not region.is_empty():
                    actual[chip, semantic] = [(None, region.merged())]

    layers, covered = [], set()
    for chip, semantic, material, low, high, origin in rows:
        for role in ("ground", "base_metal") if semantic == "base_metal" else (semantic,):
            key = chip, role
            groups = actual.get(key)
            if groups is None:
                continue
            z = [round(low * 1e6, 9), round(high * 1e6, 9)]
            vertices, faces, owners = _mesh(groups, *z, origin, DBU)
            if not faces:
                continue
            covered.add(key)
            mapping = tech.bonding_layers.get(chip, {}).get(semantic) or tech.layers.get(semantic)
            layers.append(
                {
                    "die": chip,
                    "role": role or "substrate",
                    "material": material,
                    "z_um": z,
                    "mask": f"{mapping.layer}/{mapping.datatype}" if mapping else None,
                    "vertices": vertices,
                    "faces": faces,
                    "owners": owners,
                }
            )
    return {
        "units": "µm",
        "technology": tech.name,
        "scene_revision": design._layout_revision,
        "source": source,
        "process_revision": revision,
        "schematic": schematic,
        "layers": layers,
        "omitted": sorted(
            f"{chip}.{role or 'substrate'}" for chip, role in actual.keys() - covered
        ),
    }
