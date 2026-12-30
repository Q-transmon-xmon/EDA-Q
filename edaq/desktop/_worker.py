"""Single-use layout worker. The desktop communicates by files, never by live Qt/PDK objects."""

import json
import sys
from pathlib import Path

from ._i18n import tr


def _points(coords):
    return [[round(float(x) * 1e6, 3), round(float(y) * 1e6, 3)] for x, y, *_ in coords]


def snapshot(design, project, profile):
    from ._document import graph_of

    graph = graph_of(project.document)
    items = {}
    keys = (
        "island_width",
        "island_height",
        "island_gap",
        "width",
        "gap",
        "trace_width",
        "radius",
        "jj_width",
    )
    for name, c in design.components.items():
        role = "qubit" if name in graph.nodes else "coupler" if c.chip == "quantum" else c.role
        attrs = {k: round(float(c.options[k]) * 1e6, 3) for k in keys if k in c.options}
        if hasattr(c, "centerline_points"):
            attrs["length"] = round(c.get_length() * 1e6, 3)
        items[name] = {
            "role": role,
            "chip": c.chip,
            "attrs": attrs,
            "geometry": [],
            "overview": [],
            "links": [],
        }
    for row in design.geometry.polygons.itertuples():
        if row.helper or row.subtract or row.layer != "base_metal":
            continue
        shape = row.geometry
        for polygon in getattr(shape, "geoms", [shape]):
            if polygon.is_empty:
                continue
            for key, geom in (
                ("geometry", polygon),
                ("overview", polygon.simplify(2e-6, preserve_topology=True)),
            ):
                items[row.component_name][key].append(
                    [_points(geom.exterior.coords)] + [_points(i.coords) for i in geom.interiors]
                )
    for links in (design.connectivity.capacitive_links, design.connectivity.field_links):
        for link in links.values():
            a, b = link.left.component, link.right.component
            for x, y in ((a, b), (b, a)):
                if y not in items[x]["links"]:
                    items[x]["links"].append(y)
    checks = design.metadata["verification"]["checks"]
    if not checks or not all(x["passed"] for x in checks):
        raise ValueError(tr("几何检查未通过"))
    return {
        "technology": design.metadata["technology"],
        "positions": graph.positions,
        "items": items,
        "size": {
            k: [round(v * 1e6, 3) for v in design.chips[k]["size"]] for k in ("quantum", "carrier")
        },
        "checks": [[v["name"], v["passed"]] for v in checks],
        "profile": profile,
        "layout_revision": design._layout_revision,
        "pdk_revision": design._layout_recipe.document["profiles"][profile]["pdk_revision"],
    }


def run(job, workspace):
    from edaq.layout.project import LayoutProject, build_layout_project

    if job.get("structure_delivery") is not None:
        from edaq.renderers.flipchip_v1_scene import build_flipchip_v1_scene

        return {"structure": build_flipchip_v1_scene(job["structure_delivery"] or None)}
    project = LayoutProject(job["project"])
    profile = job["profile"]
    if job.get("study") is not None:
        from ._study_tasks import run_study

        return run_study(job, project, workspace)
    if job.get("output"):
        # Only the parent publishes the verified directory, after cancellation checks.
        report = build_layout_project(
            project, profile, Path(job["output"]), pdk_path=job["pdk_path"]
        )
        if not report["connectivity_passed"]:
            raise ValueError(tr("双片掩膜连通性回读失败"))
        return {"verified": True}
    design = project.make_design(profile, pdk_path=job["pdk_path"])
    result = snapshot(design, project, profile)
    if job.get("structure"):
        from edaq.renderers.chip_scene import build_chip_scene

        result["structure"] = build_chip_scene(design)
    if job.get("review") is not None:
        from ._mask_data import review

        result["review"] = review(design, job["review"], workspace)
    return result


def _write_meshes(scene, workspace):
    import numpy as np

    arrays = {}
    for i, row in enumerate(scene["layers"]):
        arrays[f"points_{i}"] = np.asarray(row.pop("vertices"), dtype=np.float64)
        arrays[f"faces_{i}"] = np.asarray(row.pop("faces"), dtype=np.int32)
    np.savez(workspace / "structure.npz", **arrays)


def _main():
    import logging

    logging.disable(logging.INFO)
    workspace = Path(sys.argv[1]).resolve()
    try:
        job = json.loads((workspace / "request.json").read_text(encoding="utf-8"))
        if job.get("study"):
            import os

            # A one-shot process keeps solver scratch files out of the source checkout.
            os.environ.setdefault(
                "EDAQ_AGENT_WORKSPACE", str(Path(job["study_folder"]).parent.parent)
            )
            folder = Path(job["study_folder"])
            folder.mkdir(parents=True, exist_ok=False)
            os.chdir(folder)
        result = run(job, workspace)
        if "structure" in result:
            _write_meshes(result["structure"], workspace)
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except Exception as exc:
        text = json.dumps({"error": f"{type(exc).__name__} · {exc}"}, ensure_ascii=False)
    (workspace / "result.json").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    _main()
