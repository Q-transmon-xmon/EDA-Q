"""Dispatch one analysis task in the isolated desktop worker."""

import json
import math
from pathlib import Path

from edaq.interfaces.analysis import content_revision

from ._i18n import tr


def candidate(project, target, width):
    from ._study import width_window

    if content_revision(project.document) != target["project"]:
        raise ValueError(tr("原工程已变化"))
    if target["name"] not in project.document["topology"]["nodes"]:
        raise ValueError(tr("只能调整量子比特电容岛宽度"))
    width = width_window(target)._check(width)
    return project.with_profile_overlay(
        target["profile"],
        {"devices": {target["name"]: {"options": {"island_width": width * 1e-6}}}},
    )


def _write(path, payload):
    path.write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8"
    )


def run_study(job, project, workspace):
    from ._worker import snapshot

    request = job["study"]
    target = request["subject"]
    profile = job["profile"]
    if target["profile"] != profile or target["project"] != content_revision(project.document):
        raise ValueError(tr("分析任务与工程不匹配"))
    folder = Path(job["study_folder"])
    if not folder.is_dir():
        folder.mkdir(parents=True, exist_ok=False)
    kind = request["kind"]
    results = {}
    _write(folder / "task.json", request)
    project.save(folder / "project.json")
    try:
        if kind in ("tune", "circuit", "verify"):
            from ._study import screen

            result = screen(request, folder)
        else:
            if kind == "validate":
                project = candidate(project, target, request["width"])
            elif kind not in ("prepare", "mesh", "solve"):
                raise ValueError(tr("未知分析操作"))
            doc = project.document
            doc["profiles"][profile]["pdk_revision"] = target["pdk"]
            design = type(project)(doc).make_design(profile, pdk_path=job["pdk_path"])
            if kind == "validate":
                data = snapshot(design, project, profile)
                actual = data["items"][target["name"]]["attrs"]["island_width"]
                if not math.isclose(actual, request["width"], rel_tol=0, abs_tol=1e-6):
                    raise ValueError(tr("PDK 生成的实际宽度与候选不符"))
                results["preview"] = data
                result = {
                    "width": actual,
                    "layout": data["layout_revision"],
                    "checks": data["checks"],
                    "project": content_revision(project.document),
                }
                project.save(folder / "candidate.json")
            else:
                from ._study_em import evaluate_em

                result = evaluate_em(design, request, folder, workspace)
        if (workspace / "cancel").exists():
            raise InterruptedError(tr("已取消，未采纳结果"))
        report = {"task": request, "result": result, "fabrication_released": False}
        _write(folder / "report.json", report)
        return {**results, "study": report}
    except Exception as exc:
        _write(folder / "failure.json", {"kind": kind, "error": str(exc)})
        raise
