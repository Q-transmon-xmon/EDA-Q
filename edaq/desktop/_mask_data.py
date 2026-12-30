"""Mask inspection in a worker. Keep exact KLayout regions independent of display paths."""

import hashlib
import json
import math
import shutil
from pathlib import Path

import klayout.db as db
import klayout.rdb as rdb

from edaq.layout.extracted_connectivity import verify_exported_connectivity
from edaq.layout.project import _net_manifest, _write_dual_masks

from ._i18n import tr

FORMATS = ("gds", "oas")


def _write(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8"
    )


def _bounds(box, scale=1.0, mirror=False):
    x0, y0, x1, y1 = box.left, box.bottom, box.right, box.top
    if mirror:
        x0, x1 = -x1, -x0
    return [round(v * scale, 9) for v in (x0, y0, x1, y1)]


def _read(path, spec):
    layout = db.Layout()
    layout.read(str(path))
    cell = layout.cell(spec["cell"])
    if cell is None:
        raise ValueError(tr("{} 缺少顶层单元 {}", path.name, spec["cell"]))
    regions = {}
    for i in layout.layer_indexes():
        info = layout.get_info(i)
        region = db.Region(cell.begin_shapes_rec(i)).merged()
        if region.is_empty():
            continue
        if spec["mirror_x"]:
            region.transform(db.ICplxTrans(db.ICplxTrans.M90))
        regions[info.layer, info.datatype] = region
    return layout.dbu, regions


def _difference(actual, expected, scale, die, layer, source, issues):
    delta = (actual ^ expected).merged()
    if delta.is_empty():
        return delta
    for polygon in delta.each():
        area = polygon.area2() * scale**2 / 2
        issues.append(
            {
                "kind": "xor",
                "die": die,
                "rule": source,
                "layer": layer,
                "format": "gds" if source.startswith("GDS") else "oas",
                "bbox": _bounds(polygon.bbox(), scale),
                "area_um2": area,
                "detail": f"{layer}  ·  差异面积 {area:.6g} µm²",
            }
        )
    return delta


def compare_layers(directory, baseline, dies, technology, paths, issues):
    """All comparisons use integer DBU. Reject mismatched grids instead of snapping them."""
    layers = []
    for die, spec in dies.items():
        lookup = {
            (v.layer, v.datatype): (k, v.polarity)
            for k, v in {**technology.layers, **technology.bonding_layers.get(die, {})}.items()
        }
        raw = {fmt: _read(directory / spec["files"][fmt], spec) for fmt in FORMATS}
        # Each external format has its own independently regenerated reference.
        if baseline != directory:
            raw.update(
                {fmt + "_base": _read(baseline / spec["files"][fmt], spec) for fmt in FORMATS}
            )
        scale = raw["oas"][0]
        if not all(math.isclose(dbu, scale, rel_tol=1e-12) for dbu, _ in raw.values()):
            raise ValueError(tr("{} 掩膜数据库单位不一致，无法在同一整数网格上比较", die))
        for pair in sorted(set().union(*(regions for _, regions in raw.values()))):
            key = f"{pair[0]}/{pair[1]}"
            semantic, polarity = lookup.get(pair, ("other", "unknown"))
            shapes = {k: r.get(pair, db.Region()) for k, (_, r) in raw.items()}
            gds, oas = shapes["gds"], shapes["oas"]
            delta = _difference(gds, oas, scale, die, key, "GDS ↔ OASIS", issues)
            mismatch = not delta.is_empty()
            if baseline != directory:
                for fmt in FORMATS:
                    extra = _difference(
                        shapes[fmt],
                        shapes[fmt + "_base"],
                        scale,
                        die,
                        key,
                        fmt.upper() + " ↔ 设计",
                        issues,
                    )
                    delta += extra
            counts = {fmt: shapes[fmt].count() for fmt in FORMATS}
            rec = {
                "die": die,
                "pair": key,
                "semantic": semantic,
                "polarity": polarity,
                "dbu_um": scale,
                "counts": counts,
                "vertices": sum(p.num_points() for p in oas.each()),
                "paths": {},
                "different": not delta.is_empty(),
                "formats_differ": mismatch,
            }
            rec["paths"]["oas"] = paths.add(oas, scale)
            rec["paths"]["gds"] = paths.add(gds, scale) if mismatch else rec["paths"]["oas"]
            if not delta.is_empty():
                rec["paths"]["xor"] = paths.add(delta.merged(), scale)
            layers.append(rec)
    return layers


def _value_box(value):
    if value.is_box():
        return value.box()
    for kind in ("polygon", "edge", "edge_pair", "path"):
        if getattr(value, "is_" + kind)():
            return getattr(value, kind)().bbox()
    return None


def read_markers(path, die, spec):
    """Use top-cell micrometre geometry only. Text is evidence, never a guessed location."""
    database = rdb.ReportDatabase("EDA-Q")
    database.load(str(path))
    result = []
    for item in database.each_item():
        rule = database.category_by_id(item.category_id())
        cell = database.cell_by_id(item.cell_id()).name()
        marker = {
            "kind": "drc",
            "die": die,
            "rule": rule.name(),
            "detail": rule.description,
            "cell": cell,
            "report": path.name,
        }
        box = db.DBox()
        evidence = []
        for value in item.each_value():
            evidence.append(value.to_s())
            bounds = _value_box(value)
            if cell == spec["cell"] and bounds is not None:
                box += bounds
        if not box.empty():
            marker["bbox"] = _bounds(box, mirror=spec["mirror_x"])
        marker["values"] = evidence
        result.append(marker)
    return result


def _contacts(check, issues):
    for issue in check["issues"]:
        endpoints = issue.get("endpoints", [issue.get("endpoint", {})])
        failed_dies = {err["die"] for err in issue.get("errors", []) if "die" in err}
        failed_die = next(iter(failed_dies)) if len(failed_dies) == 1 else ""
        die = issue.get("die") or (endpoints and endpoints[0].get("die")) or failed_die
        marker = {
            "kind": "net",
            "die": die,
            "rule": issue["code"],
            "format": check["format"],
            "detail": check["format"].upper()
            + "  ·  "
            + str(issue.get("net") or issue.get("nets") or issue.get("transition") or die),
            "objects": sorted({e["component"] for e in endpoints if e.get("component")}),
        }
        positions = [e["position_m"] for e in endpoints if "position_m" in e]
        if "position_m" in issue:
            positions.append(issue["position_m"])
        if positions:
            xs, ys = zip(*positions, strict=True)
            marker["bbox"] = [round(v * 1e6, 9) for v in (min(xs), min(ys), max(xs), max(ys))]
            marker["detail"] += "  ·  端点范围" if len(positions) > 1 else "  ·  端点"
        issues.append(marker)


def _associate(design, issues):
    from shapely import STRtree, box

    if not issues:
        return
    rows = [r for r in design.geometry.polygons.itertuples() if not r.helper]
    tree = STRtree([r.geometry for r in rows])
    for issue in issues:
        if "bbox" not in issue or "objects" in issue:
            continue
        rect = box(*(v / 1e6 for v in issue["bbox"]))
        hits = tree.query(rect, predicate="intersects")
        issue["objects"] = sorted(
            {
                rows[i].component_name
                for i in hits
                if design.components[rows[i].component_name].chip == issue["die"]
            }
        )


def run_deck(directory, dies, provider, executable, issues, workspace):
    from edaq.pdk.drc import run_qfoundry_drc

    reports = {}
    for die, spec in dies.items():
        if (workspace / "cancel").exists():
            raise InterruptedError(tr("验证已取消"))
        path = directory / (die + ".lyrdb")
        result = run_qfoundry_drc(
            directory / spec["files"]["oas"],
            path,
            pdk_path=provider.root,
            executable=executable,
            cell=spec["cell"],
            size_m=spec["size_m"],
        )
        reports[die] = result
        if result["status"] == "backend_error":
            issues.append(
                {"kind": "error", "die": die, "rule": "KLayout", "detail": result["error"]}
            )
        else:
            items = read_markers(path, die, spec)
            if len(items) != result["violations"]:
                raise ValueError(tr("DRC 报告条目数与原厂结果不一致"))
            issues.extend(items)
    return reports


def review(design, request, workspace):
    from ._mask_paths import PathWriter

    directory = workspace / "evidence"
    directory.mkdir()
    source = request.get("source")
    baseline = directory / "regenerated" if source else directory
    dies = _write_dual_masks(design, baseline)
    if source:
        # Only filenames generated from this validated recipe are read. Never trust the
        # candidate's paths, transforms, connectivity claims or saved check results.
        for spec in dies.values():
            for file in spec["files"].values():
                shutil.copyfile(Path(source) / file, directory / file)
    _write(directory / "connectivity-check.json", _net_manifest(design, dies))
    design._layout_recipe.save(directory / "project.lock.json")
    profile = design._layout_profile
    tech = design.pdk.technology
    revision = design._layout_recipe.document["profiles"][profile]["pdk_revision"]
    issues: list[dict] = []
    paths = PathWriter()
    layers = compare_layers(directory, baseline, dies, tech, paths, issues)
    paths.save(workspace / "display.bin")
    checks = [verify_exported_connectivity(directory, format=fmt) for fmt in FORMATS]
    for check in checks:
        _contacts(check, issues)
    drc = {}
    if request.get("executable"):
        if design._layout_recipe.document["profiles"][profile]["backend"] != "qfoundry":
            raise ValueError(tr("参考工艺没有原厂规则"))
        active = workspace / "running-deck"
        active.touch()
        try:
            drc = run_deck(directory, dies, design.pdk, request["executable"], issues, workspace)
        finally:
            active.unlink(missing_ok=True)
    _associate(design, issues)
    for issue in issues:
        identity = {
            k: issue.get(k)
            for k in (
                "kind",
                "die",
                "rule",
                "cell",
                "format",
                "layer",
                "bbox",
                "values",
                "objects",
                "area_um2",
            )
        }
        issue["id"] = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    status = (
        "not_requested"
        if not drc
        else (
            "backend_error"
            if any(v["status"] == "backend_error" for v in drc.values())
            else "clean" if all(v["passed"] for v in drc.values()) else "violations"
        )
    )
    report = {
        "schema_version": 1,
        "profile": profile,
        "pdk_revision": revision,
        "layout_revision": design._layout_revision,
        "dies": dies,
        "source": "external" if source else "generated",
        "issues": issues,
        "layers": layers,
        "extracted_connectivity": checks,
        "connectivity_passed": all(c["passed"] for c in checks),
        "mask_match": not any(i["kind"] == "xor" for i in issues),
        "process_drc": drc,
        "drc_status": status,
        "fabrication_released": False,
    }
    # Binary path indices belong to this display session, not to saved evidence.
    archived = {
        **report,
        "layers": [{k: v for k, v in layer.items() if k != "paths"} for layer in layers],
    }
    _write(directory / "review-report.json", archived)
    shutil.make_archive(str(workspace / "evidence"), "zip", directory)
    return report
