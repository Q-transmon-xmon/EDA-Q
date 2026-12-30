"""Plan, execute, verify and consolidate experience across local agent sessions."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from edaq.interfaces.analysis import content_revision

from . import _experience as memory
from ._verifier import HINTS, checks_for, evaluate

_KNOWN_UNITS = {
    "aF",
    "fF",
    "pF",
    "nF",
    "uF",
    "mF",
    "F",
    "pH",
    "nH",
    "uH",
    "mH",
    "H",
    "Hz",
    "kHz",
    "MHz",
    "GHz",
    "THz",
}


def _document(path):
    from .tools import _path

    try:
        data = json.loads(_path(str(path)).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _features(tool, args):
    """Separate compatibility, technique and input identity. Never persist raw tool data."""
    recipe: dict[str, Any] = {}
    if tool == "edaq_circuit_solve":
        branches = args["elements"]
        kinds = sorted({b["kind"] for b in branches})
        units = {}
        for kind in kinds:
            values = {b["value"]["unit"] for b in branches if b["kind"] == kind}
            units[kind] = (
                next(iter(values)) if len(values) == 1 and values <= _KNOWN_UNITS else "other"
            )
        recipe["units"] = units
        options = args.get("options", {})
        recipe["options"] = {
            k: v for k, v in options.items() if k in ("levels", "cutoff") and type(v) is int
        }
        shape = [len(args["node_names"]), sorted(b["kind"] for b in branches)]
        # Changing names or output paths does not provide independent evidence.
        case = [
            sorted(
                (
                    b["kind"],
                    b["u"],
                    b["v"],
                    float(b["value"]["value"]),
                    b["value"]["unit"],
                    float(b.get("flux", 0)),
                )
                for b in branches
            ),
            float(args.get("offset_charge", 0)),
        ]
        return shape, recipe, case
    if tool == "edaq_em_solve":
        recipe["mesh_um"] = args.get("mesh_um", 80)
        return [args["backend"], args["template"]], recipe, args["template"]
    if tool == "edaq_geosynth_plan":
        recipe["pads"] = "explicit" if "pads" in args else "automatic"
        recipe["overrides"] = sorted(
            set(args) & {"pad_stub", "lane_spacing", "centerline_clearance"}
        )
        return [bool(args.get("obstacles")), len(args["targets"])], recipe, args
    if tool == "edaq_layout_verify":
        directory = Path(args["directory"])
        lock = _document(directory / "project-report.json")
        recipe["format"] = args.get("format", "gds")
        return [lock.get("backend"), lock.get("pdk_revision"), recipe["format"]], recipe, None
    doc = args["document"] if "document" in args else _document(args["project"])
    profiles = doc.get("profiles")
    if not isinstance(profiles, dict):
        profiles = {}
    if tool == "edaq_layout_build":
        profiles = {args["profile"]: profiles.get(args["profile"])}
        recipe["run_drc"] = args.get("run_drc", False)
    else:
        recipe["schema_version"] = (
            doc.get("schema_version") if doc.get("schema_version") in (1, 2) else None
        )
    scope = sorted(
        content_revision([p.get("backend"), p.get("pdk_revision")])
        for p in profiles.values()
        if isinstance(p, dict)
    )
    return [scope, recipe.get("run_drc")], recipe, [doc.get("topology"), profiles]


def _identity(request):
    tool, args = request["tool"], request["arguments"]
    shape, recipe, case = _features(tool, args)
    scope = content_revision(
        [memory.POLICY, tool, shape, request.get("context"), request.get("targets")]
    )
    return scope, recipe, content_revision(case)


def _retry_key(tool, args):
    """A unit correction must keep the numeric values and circuit connections intact."""
    if tool == "edaq_circuit_solve":
        return content_revision(
            [
                sorted(
                    (b["kind"], b["u"], b["v"], b["value"]["value"], b.get("flux", 0))
                    for b in args["elements"]
                ),
                args.get("offset_charge", 0),
            ]
        )
    if tool == "edaq_geosynth_plan":
        return content_revision([args["targets"], args["bounds"], args.get("obstacles")])
    return None


def _repair(previous, recipe):
    return {
        "failed_checks": [k for k, passed in previous["checks"].items() if not passed],
        "changes": {
            key: {"from": previous["recipe"].get(key), "to": value}
            for key, value in recipe.items()
            if previous["recipe"].get(key) != value
        },
    }


def _advice(cards, recipe, findings):
    """Only recommend a previously observed correction for matching symptoms."""
    for card in cards:
        if card["status"] != "verified":
            continue
        for repair in card["repairs"]:
            changes = repair["changes"]
            if (
                changes
                and set(repair["failed_checks"]) & set(findings)
                and all(recipe.get(k) == v["from"] for k, v in changes.items())
                and all(recipe.get(k) == v for k, v in card["recipe"].items() if k not in changes)
            ):
                return {"review_changes": changes, "evidence": card["evidence"]}
    return None


def _evidence_digest(result):
    """Bind an experience to returned physical outputs and revision identifiers."""
    report = result.get("report", {})
    checks = report.get("extracted_connectivity", [])
    return content_revision(
        {
            "outputs": result.get("outputs"),
            "request": result.get("request_id"),
            "backend": result.get("backend", report.get("backend")),
            "project": result.get("project_revision", report.get("project_revision")),
            "process": report.get("pdk_revision"),
            "connectivity": result.get("connectivity_revision"),
            "geometry": result.get("geometry_revision"),
            "mask_revisions": [
                [c.get("geometry_revision"), c.get("connectivity_revision")] for c in checks
            ],
            "routes": result.get("routes"),
        }
    )


def harness(request, *, run):
    from ._worker import invoke
    from .tools import _workspace

    tool, args = request["tool"], request["arguments"]
    path = memory.journal_path(_workspace())
    scope, recipe, case = _identity(request)
    retry_key = _retry_key(tool, args)
    events = memory.history(path, scope)
    previous = None
    if "retry_of" in request:
        previous = next((e for e in events if e["run_id"] == request["retry_of"]), None)
        if previous is None or previous["passed"]:
            raise ValueError("retry_of requires a recent failed run in this same context")
    risk = memory.risks(events)
    before, after = checks_for(tool, args, request.get("targets"), risk)
    started = time.monotonic()
    verdicts = evaluate(before, {})
    failures = [k for k, passed in verdicts.items() if not passed]
    cards = memory.playbook(events)
    plan = {
        "policy": memory.POLICY,
        "scope": scope,
        "history_size": len(events),
        "check_order": [*before, "execution", *after],
        "risk": risk,
        "playbook": cards,
        "preflight": verdicts.copy(),
        "guidance": {k: HINTS[k] for k in dict.fromkeys([*failures, *risk])},
        "suggestion": _advice(cards, recipe, failures or list(risk)),
    }
    if not run:
        return plan

    execution = witness = None
    if not failures:
        execution = invoke(tool, args)
        verdicts["execution"] = execution["ok"]
        if execution["ok"]:
            result = execution["result"]
            verdicts.update(evaluate(after, result))
            if all(verdicts.values()):
                witness = _evidence_digest(result)
            if tool == "edaq_layout_verify":
                case = content_revision(
                    [result.get("geometry_revision"), result.get("connectivity_revision")]
                )
    passed = all(verdicts.values())
    record = {
        "case": case,
        "recipe": recipe,
        "checks": verdicts,
        "passed": passed,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
        "retry_of": request.get("retry_of"),
        "evidence_digest": witness,
        "retry_key": retry_key,
        "repair": (
            _repair(previous, recipe)
            if previous and passed and previous.get("retry_key") == retry_key
            else None
        ),
    }
    result = {
        "plan": plan,
        "execution": execution,
        "passed": passed,
        "checks": verdicts,
        "skipped": [k for k in plan["check_order"] if k not in verdicts],
        "findings": {k: HINTS[k] for k, ok in verdicts.items() if not ok},
        "elapsed_ms": record["elapsed_ms"],
        "evidence_digest": witness,
        "repair": record["repair"],
    }
    try:
        result["run_id"] = memory.append(path, tool, scope, record)
    except (OSError, sqlite3.Error) as exc:
        # Do not obscure completed solver work or encourage accidental duplicate builds.
        result["run_id"] = None
        result["storage_error"] = str(exc)
    return result
