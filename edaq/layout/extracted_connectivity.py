"""Extract physical conductors and declared contacts from the exported masks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import klayout.db as kdb

from edaq.interfaces.analysis import content_revision

_Node = tuple[str, str, int]


class _Mask:
    def __init__(self, filename, layout, spec):
        import klayout.db as kdb

        self.filename = filename
        self.layout = layout
        self.cell = layout.cell(spec["cell"])
        if self.cell is None:
            raise ValueError(f"{filename}: missing cell {spec['cell']!r}")
        self.scale = 1e6 / layout.dbu
        self.mirror = spec.get("mirror_x", False)
        hx, hy = (round(d * self.scale / 2) for d in spec["size_m"])
        self.floor = kdb.Box(-hx, -hy, hx, hy)
        self.layers: dict[tuple[int, int], kdb.Region] = {}

    def read(self, pair):
        import klayout.db as kdb

        key = tuple(pair)
        if key not in self.layers:
            index = self.layout.find_layer(*pair)
            region = (
                kdb.Region()
                if index is None
                else kdb.Region(self.cell.begin_shapes_rec(index)).merged()
            )
            if self.mirror:
                region.transform(kdb.ICplxTrans(kdb.ICplxTrans.M90))
            self.layers[key] = region
        return self.layers[key]

    def point(self, xy):
        import klayout.db as kdb

        return kdb.Point(*(round(x * self.scale) for x in xy))

    def signature(self):
        digest = hashlib.sha256()
        for index in sorted(
            self.layout.layer_indexes(),
            key=lambda i: (self.layout.get_info(i).layer, self.layout.get_info(i).datatype),
        ):
            info = self.layout.get_info(index)
            region = self.read((info.layer, info.datatype))
            if region.is_empty():
                continue
            digest.update(f"{info.layer}/{info.datatype}\n".encode())
            for polygon in sorted(p.to_s() for p in region.each()):
                digest.update((polygon + "\n").encode())
        return {"dbu_um": self.layout.dbu, "mask_sha256": digest.hexdigest()}


class _Plane:
    def __init__(self, mask, spec):
        from itertools import chain

        import klayout.db as kdb

        signal, cuts = kdb.Region(), kdb.Region()
        for layer in spec["positive_layers"]:
            signal += mask.read(layer)
        for layer in spec["negative_layers"]:
            cuts += mask.read(layer)
        if spec["negative_layers"]:
            floor = kdb.Region(mask.floor)
            signal = (signal + (floor - cuts)) & floor
        self.polygons = list(signal.merged().each())
        self.layers = list(chain(spec["positive_layers"], spec["negative_layers"]))
        self.ground_plane = spec.get("ground_plane", False)
        corner = kdb.Point(mask.floor.left + 1, mask.floor.bottom + 1)
        ground = self.at(corner) if self.ground_plane else []
        self.ground = ground[0] if len(ground) == 1 else None

    def at(self, point):
        return [
            i for i, p in enumerate(self.polygons) if p.bbox().contains(point) and p.inside(point)
        ]

    def under(self, area):
        import klayout.db as kdb

        return [
            i
            for i, p in enumerate(self.polygons)
            if p.bbox().overlaps(area.bbox()) and (kdb.Region(p) & area).area() > 0
        ]


def _layout_masks(directory, manifest, format):
    import klayout.db as kdb

    layouts: dict[str, kdb.Layout] = {}
    masks: dict[str, _Mask] = {}
    planes: dict[tuple[str, str], _Plane] = {}
    for die, spec in manifest["dies"].items():
        filename = spec["files"][format]
        if filename not in layouts:
            layout = kdb.Layout()
            layout.read(str(directory / filename))
            layouts[filename] = layout
        mask = masks[die] = _Mask(filename, layouts[filename], spec)
        for name, plane in spec.get("planes", {"base_metal": spec}).items():
            planes[die, name] = _Plane(mask, plane)
    return masks, planes


def _location(landing, default_die=None):
    return landing.get("die", default_die), landing.get("plane", "base_metal")


def _contact(name, xy, landing, masks, planes):
    import klayout.db as kdb

    location = _location(landing)
    mask, plane = masks[location[0]], planes[location]
    point = mask.point(xy)
    layers = landing["masks"]
    if not layers or len({tuple(layer) for layer in layers}) != len(layers):
        raise ValueError(f"{name}: contact requires distinct masks on each landing")
    footprint = None
    for layer in layers:
        matches = [
            p for p in mask.read(layer).each() if p.bbox().contains(point) and p.inside(point)
        ]
        if len(matches) != 1:
            return None, [], {"cause": "absent_or_ambiguous_contact_mask", "layer": layer}
        region = kdb.Region(matches[0])
        footprint = region if footprint is None else footprint & region
    assert footprint is not None
    hits = plane.under(footprint)
    if len(hits) != 1 or plane.at(point) != hits:
        return footprint, [], {"cause": "absent_or_multiple_conductors", "layers": plane.layers}
    return footprint, [(*location, hits[0])], None


def _transitions(manifest, masks, planes, join, issues):
    contacts = []
    names = set()
    for transition in manifest.get("transitions", []):
        name, xy = transition["name"], transition["position_m"]
        if name in names:
            raise ValueError(f"Duplicate exported transition {name!r}")
        names.add(name)
        landings = transition["landings"]
        if transition["kind"] not in {"via", "bump"} or len(landings) != 2:
            raise ValueError(f"{name}: a via or bump needs two physical landings")
        locations = [_location(side) for side in landings]
        if locations[0] == locations[1] or (locations[0][0] != locations[1][0]) != (
            transition["kind"] == "bump"
        ):
            raise ValueError(f"{name}: transition kind disagrees with its planes or dies")
        scales = {masks[die].scale for die, _ in locations}
        if len(scales) != 1:
            raise ValueError(f"{name}: transition masks need a common export grid")
        bodies, anchors, errors = [], [], []
        for landing in landings:
            footprint, nodes, error = _contact(name, xy, landing, masks, planes)
            bodies.append(footprint)
            anchors.extend(nodes)
            if error:
                errors.append({**error, "die": landing["die"], "plane": _location(landing)[1]})
        if not errors and (bodies[0] & bodies[1]).area() == 0:
            errors.append({"cause": "landings_do_not_overlap"})
        if errors:
            issues.append(
                {
                    "code": "open_transition",
                    "transition": name,
                    "kind": transition["kind"],
                    "position_m": xy,
                    "errors": errors,
                }
            )
            continue
        join(*anchors)
        contacts.append((transition, anchors[0]))
    return contacts


def verify_exported_connectivity(directory: str | Path, *, format: str = "gds") -> dict:
    """Compare declared endpoints and via/bump landings to exported geometry.

    Version 2 supports distinct conductive planes per die and explicit contacts.
    Contact footprints must overlap both landings in assembly coordinates.
    """
    if format not in {"gds", "oas"}:
        raise ValueError("Layout format must be gds or oas")
    directory = Path(directory)
    manifest = json.loads((directory / "connectivity-check.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") not in {1, 2}:
        raise ValueError("Unsupported connectivity manifest version")
    masks, planes = _layout_masks(directory, manifest, format)
    if not manifest["nets"] and not manifest.get("transitions"):
        raise ValueError("Connectivity manifest declares no nets or transitions")
    roots: dict[_Node, _Node] = {}

    def root(node):
        while node in roots:
            node = roots[node]
        return node

    def join(a, b):
        a, b = root(a), root(b)
        if a != b:
            roots[b] = a

    issues: list[dict] = []
    contacts = _transitions(manifest, masks, planes, join, issues)
    ground = {root((*key, p.ground)) for key, p in planes.items() if p.ground is not None}
    for (die, name), plane in planes.items():
        if plane.ground_plane and plane.ground is None:
            issues.append(
                {
                    "code": "missing_ground",
                    "die": die,
                    "plane": name,
                    "file": masks[die].filename,
                    "layers": plane.layers,
                }
            )
    for transition, node in contacts:
        if transition.get("grounded") and root(node) not in ground:
            issues.append(
                {
                    "code": "transition_ground_mismatch",
                    "transition": transition["name"],
                    "position_m": transition["position_m"],
                }
            )

    by_conductor: dict[_Node, dict[str | None, list]] = {}
    for net in manifest["nets"]:
        chip = net.get("chip")
        group = None if net["grounded"] else net["name"]
        found = set()
        evidence = []
        for endpoint in net["endpoints"]:
            key = _location(endpoint, chip)
            mask, plane = masks[key[0]], planes[key]
            item = {
                **endpoint,
                "die": key[0],
                "plane": key[1],
                "file": mask.filename,
                "layers": plane.layers,
            }
            evidence.append(item)
            matches = plane.at(mask.point(endpoint["position_m"]))
            if len(matches) != 1:
                issues.append(
                    {
                        "code": "missing_endpoint" if not matches else "ambiguous_endpoint",
                        "net": net["name"],
                        "endpoint": endpoint,
                        "die": key[0],
                        "file": mask.filename,
                        "layers": plane.layers,
                    }
                )
                continue
            node = root((*key, matches[0]))
            found.add(node)
            by_conductor.setdefault(node, {}).setdefault(group, []).append(
                {"net": net["name"], **item}
            )
        locus = (
            {"file": evidence[0]["file"], "layers": evidence[0]["layers"]}
            if evidence
            and all(
                (item["die"], item["plane"]) == (evidence[0]["die"], evidence[0]["plane"])
                for item in evidence
            )
            else {}
        )
        if len(found) > 1:
            issues.append(
                {
                    "code": "open_net",
                    "net": net["name"],
                    "die": chip,
                    "endpoints": evidence,
                    **locus,
                }
            )
        if (net["grounded"] and (not found or not found <= ground)) or (
            not net["grounded"] and found & ground
        ):
            issues.append(
                {
                    "code": "ground_mismatch",
                    "net": net["name"],
                    "die": chip,
                    "endpoints": evidence,
                    **locus,
                }
            )

    for (die, name, _), groups in by_conductor.items():
        if len(groups) > 1:
            endpoints = [ep for members in groups.values() for ep in members]
            issues.append(
                {
                    "code": "short",
                    "die": die,
                    "plane": name,
                    "file": masks[die].filename,
                    "layers": planes[die, name].layers,
                    "nets": sorted({ep["net"] for ep in endpoints}),
                    "endpoints": endpoints,
                }
            )
    return {
        "format": format,
        "passed": not issues,
        "nets_checked": len(manifest["nets"]),
        "transitions_checked": len(manifest.get("transitions", [])),
        "connected_transitions": len(contacts),
        "connectivity_revision": content_revision(manifest),
        "geometry_revision": content_revision(
            {die: mask.signature() for die, mask in masks.items()}
        ),
        "scope": "mask DC extraction on declared planes and physical via/bump landings",
        "issues": issues,
    }
