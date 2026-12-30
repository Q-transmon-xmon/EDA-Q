"""Fixed domain gates plus bounded extra probes triggered by recent findings."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pint.errors import PintError

from edaq.interfaces.analysis import Quantity, content_revision

_UNITS = {"C": "F", "L": "H", "J": "Hz"}
_Check = Callable[[dict[str, Any]], bool]

HINTS = {
    "nodes": "Use distinct endpoints, ground 0 and exactly the named islands 1..N.",
    "units": "Check each positive branch value against its source. C uses F, L uses H and J uses EJ/h in Hz, including compatible prefixes.",
    "spectrum": "Check the ground reference, ordered energy gaps, frequency units and positive LC modes.",
    "lc_reference": "Compare mode.1 with 1/(2*pi*sqrt(L*C)) using SI units.",
    "unit_invariance": "Compare the spectrum after converting branch values to SI units.",
    "project": "Read back the saved project and compare its revision to the submitted document.",
    "profile": "Check the profile, project revision and locked PDK revision.",
    "connectivity": "Inspect extracted opens, shorts and transition contacts in the exported masks.",
    "revisions": "Check the extraction format, geometry revision and connectivity revision.",
    "process_drc": "Inspect every requested process DRC report and resolve all violations.",
    "coverage": "Check that every target has exactly one route.",
    "geometry": "Inspect GeoSynth constraints, clearances and keepouts.",
    "route_replay": "Recheck the returned route coordinates against the original bounds, spacing and keepouts.",
    "paired_masks": "Cross-check both GDS and OASIS from the same build. Inspect issues in each format.",
    "capacitance": "Check the plate-pair self-capacitance is positive and convertible to F.",
    "native_evidence": "Check the solver, request, study and nonempty native output file.",
    "targets": "Compare outputs in the requested units. Keep the supplied target and tolerance fixed.",
    "execution": "Inspect the tool error and local dependencies before retrying.",
}


def _nodes(args):
    names = args["node_names"]
    pairs = [(b["u"], b["v"]) for b in args["elements"]]
    return (
        len(set(names)) == len(names)
        and all(u != v for u, v in pairs)
        and {i for pair in pairs for i in pair if i} == set(range(1, len(names) + 1))
    )


def _si(branch):
    return Quantity(**branch["value"]).to(_UNITS[branch["kind"]]).value


def _spectrum(args, result):
    hz = {key: Quantity(**v).to("Hz").value for key, v in result["outputs"].items()}
    levels = [hz[f"level.{i}"] for i in range(args.get("options", {}).get("levels", 6))]
    modes = [v for k, v in hz.items() if k.startswith("mode.")]
    return (
        levels[0] == 0
        and all(a <= b for a, b in zip(levels, levels[1:], strict=False))
        and (bool(modes) or any(b["kind"] == "J" for b in args["elements"]))
        and all(v > 0 for v in modes)
    )


def _lc_reference(args, result):
    expected = 1 / (2 * math.pi * math.sqrt(math.prod(_si(b) for b in args["elements"])))
    measured = Quantity(**result["outputs"]["mode.1"]).to("Hz").value
    return math.isclose(measured, expected, rel_tol=1e-9)


def _invariance(args, result):
    from .tools import call_tool

    branches = [
        {**b, "value": {"value": _si(b), "unit": _UNITS[b["kind"]]}} for b in args["elements"]
    ]
    probe = call_tool("edaq_circuit_solve", {**args, "elements": branches})
    if not probe["ok"]:
        return False
    outputs = result["outputs"]
    other = probe["result"]["outputs"]
    return outputs.keys() == other.keys() and all(
        math.isclose(
            Quantity(**value).to("Hz").value,
            Quantity(**other[key]).to("Hz").value,
            rel_tol=1e-8,
            abs_tol=1e-3,
        )
        for key, value in outputs.items()
    )


def _project(args, result):
    from edaq.layout.project import LayoutProject

    from .tools import _path

    path = _path(args["project"])
    document = LayoutProject.load(path).document
    return (
        str(path) == result["project"]
        and result["project_revision"] == content_revision(document)
        and ("document" not in args or document == LayoutProject(args["document"]).document)
    )


def _profile(args, result):
    from edaq.layout.project import LayoutProject

    from .tools import _path

    report = result["report"]
    doc = LayoutProject.load(_path(args["project"])).document
    profile = args["profile"]
    revision = report["pdk_revision"]
    locked = LayoutProject.load(_path(str(Path(args["output"]) / "project.lock.json"))).document
    return (
        report["profile"] == profile
        and report["project_revision"] == content_revision(doc)
        and report["backend"] == doc["profiles"][profile]["backend"]
        and bool(revision)
        and locked["profiles"][profile]["pdk_revision"] == revision
    )


def _connected(result):
    return result["passed"] is True and result["issues"] == []


def _build_connected(report):
    checks = report["extracted_connectivity"]
    return (
        report["passed"] is True
        and report["connectivity_passed"] is True
        and {c["format"] for c in checks} == {"gds", "oas"}
        and all(_connected(c) for c in checks)
    )


def _drc(report):
    results = report["process_drc"]
    return (
        report["drc_status"] == "clean"
        and bool(results)
        and all(r["passed"] is True for r in results.values())
    )


def _native(args, result):
    from .tools import _path

    evidence = result["evidence"]
    directory = _path(evidence["directory"])
    file = "results/terminal-C.csv" if args["backend"] == "palace" else evidence["project"]
    artifact = (directory / file).resolve()
    return (
        result["backend"] == args["backend"]
        and result["template"] == args["template"]
        and bool(result["request_id"])
        and evidence.get("request_id", result["request_id"]) == result["request_id"]
        and evidence["study"] == "capacitance"
        and directory.is_relative_to(_path(args["output"]))
        and artifact.is_relative_to(directory)
        and artifact.is_file()
        and artifact.stat().st_size > 0
    )


def _targets(targets, result):
    return all(
        math.isclose(
            Quantity(**result["outputs"][key]).to(spec["unit"]).value,
            spec["value"],
            rel_tol=0,
            abs_tol=spec["tolerance"],
        )
        for key, spec in targets.items()
    )


def _replay_routes(args, result):
    from shapely import wkt

    from edaq.layout._geosynth_constraints import propagate_constraints

    _, report = propagate_constraints(
        result["routes"],
        bounds=tuple(args["bounds"]),
        min_space=args["min_space"],
        obstacles={k: wkt.loads(v) for k, v in args.get("obstacles", {}).items()},
    )
    return report["geometry_passed"] and not report["violations"]


def _paired_masks(args, result):
    from ._worker import invoke

    other = "oas" if args.get("format", "gds") == "gds" else "gds"
    probe = invoke("edaq_layout_verify", {**args, "format": other})
    return (
        probe["ok"]
        and _connected(probe["result"])
        and probe["result"]["format"] == other
        and result["connectivity_revision"] == probe["result"]["connectivity_revision"]
    )


def checks_for(tool, args, targets, risk):
    before: dict[str, _Check] = {}
    after: dict[str, _Check] = {}
    if tool == "edaq_circuit_solve":
        before["nodes"] = lambda _: _nodes(args)
        before["units"] = lambda _: all(_si(b) > 0 for b in args["elements"])
        after["spectrum"] = lambda r: _spectrum(args, r)
        if len(args["node_names"]) == 1 and sorted(b["kind"] for b in args["elements"]) == [
            "C",
            "L",
        ]:
            after["lc_reference"] = lambda r: _lc_reference(args, r)
            if any(
                risk.get(k, 0) for k in ("units", "spectrum", "lc_reference", "unit_invariance")
            ):
                after["unit_invariance"] = lambda r: _invariance(args, r)
    elif tool in ("edaq_project_create", "edaq_project_inspect"):
        after["project"] = lambda r: _project(args, r)
    elif tool == "edaq_layout_build":
        after["profile"] = lambda r: _profile(args, r)
        after["connectivity"] = lambda r: _build_connected(r["report"])
        if args.get("run_drc"):
            after["process_drc"] = lambda r: _drc(r["report"])
    elif tool == "edaq_layout_verify":
        after["revisions"] = lambda r: (
            r["format"] == args.get("format", "gds")
            and bool(r["geometry_revision"] and r["connectivity_revision"])
        )
        after["connectivity"] = _connected
        if any(k in risk for k in ("revisions", "connectivity", "paired_masks")):
            from .tools import _path

            if _path(str(Path(args["directory"]) / "project-report.json")).is_file():
                after["paired_masks"] = lambda r: _paired_masks(args, r)
    elif tool == "edaq_geosynth_plan":
        after["coverage"] = lambda r: sorted(r["routes"]) == sorted(
            t["name"] for t in args["targets"]
        )
        after["geometry"] = lambda r: (
            r["constraints"]["geometry_passed"] is True and not r["constraints"].get("violations")
        )
        if any(k in risk for k in ("execution", "coverage", "geometry", "route_replay")):
            after["route_replay"] = lambda r: _replay_routes(args, r)
    elif tool == "edaq_em_solve":
        after["native_evidence"] = lambda r: _native(args, r)
        after["capacitance"] = lambda r: Quantity(**r["outputs"]["C.1.1"]).to("F").value > 0
    else:
        raise ValueError("No verification policy for this tool")
    if targets:
        if tool not in ("edaq_circuit_solve", "edaq_em_solve"):
            raise ValueError("Only circuit and EM outputs support quantity targets")
        after["targets"] = lambda r: _targets(targets, r)

    def ordered(checks):
        return {k: checks[k] for k in sorted(checks, key=lambda k: -risk.get(k, 0))}

    return ordered(before), ordered(after)


def evaluate(checks, result):
    verdicts = {}
    for name, check in checks.items():
        try:
            verdicts[name] = bool(check(result))
        except (LookupError, TypeError, ArithmeticError, ValueError, OSError, PintError):
            verdicts[name] = False
    return verdicts
