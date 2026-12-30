"""Small JSON-safe tool registry shared by the CLI and MCP server.

The registry is deliberately independent of any agent client. A client can use
the CLI, the stdio MCP server, or import this module in a local workflow and
receive the same validation and result structure.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, ValidationError
from pint.errors import PintError
from shapely import wkt
from shapely.errors import GEOSException

from edaq.interfaces.analysis import content_revision

from ._harness import harness


class _AgentToolError(ValueError):
    """A user-correctable tool input or domain failure."""


def _workspace() -> Path:
    value = os.environ.get("EDAQ_AGENT_WORKSPACE")
    return Path(value).expanduser().resolve() if value else Path.cwd().resolve()


def _path(value: str) -> Path:
    workspace = _workspace()
    candidate = (workspace / value).resolve()
    if candidate == workspace or not candidate.is_relative_to(workspace):
        raise _AgentToolError("Use a file or output directory inside EDAQ_AGENT_WORKSPACE")
    return candidate


def _capabilities() -> dict[str, Any]:
    from edaq import __version__
    from edaq.layout.project import project_backend_names

    environment = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "workspace": str(_workspace()),
    }
    resource_variables = (
        "EDAQ_QFOUNDRY_PDK",
        "EDAQ_KQC_SOURCE",
        "EDAQ_QPDK_SOURCE",
        "EDAQ_SQDMETAL_SOURCE",
        "EDAQ_FLIPCHIP_V1_PDK",
        "ANSYSEM_ROOT221",
        "EDAQ_KLAYOUT_EXECUTABLE",
    )
    configured = {
        var: {
            "configured": bool(value := os.getenv(var)),
            "exists": bool(value) and Path(value or "").expanduser().exists(),
        }
        for var in resource_variables
    }
    optional = {
        name: importlib.util.find_spec(name) is not None
        for name in ("klayout", "pyaedt", "mph", "gmsh", "qsupercircuit")
    }
    return {
        "edaq_version": __version__,
        "environment": environment,
        "project_backends": sorted(project_backend_names()),
        "configured_resources": configured,
        "optional_modules": optional,
        "operations": list(_IMPLEMENTATIONS),
        "resource_probe": "Configuration and import discovery only. No solver was started.",
    }


def _project_summary(project) -> dict[str, Any]:
    document = project.document
    topology = document["topology"]
    return {
        "project_schema_version": document["schema_version"],
        "project_revision": content_revision(document),
        "name": document["name"],
        "nodes": len(topology.get("nodes", topology.get("positions", {}))),
        "edges": len(topology.get("edges", [])),
        "profiles": {
            name: {"backend": profile["backend"], "pdk_revision": profile.get("pdk_revision")}
            for name, profile in document["profiles"].items()
        },
    }


def _project_create(arguments: dict[str, Any]) -> dict[str, Any]:
    from edaq.layout.project import LayoutProject

    project = LayoutProject(arguments["document"])
    path = _path(arguments["project"])
    data = json.dumps(project.document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as target:
        target.write(data)
    return {"project": str(path), **_project_summary(project)}


def _project_inspect(arguments: dict[str, Any]) -> dict[str, Any]:
    from edaq.layout.project import LayoutProject

    path = _path(arguments["project"])
    return {"project": str(path), **_project_summary(LayoutProject.load(path))}


def _layout_build(arguments: dict[str, Any]) -> dict[str, Any]:
    from edaq.layout.project import build_layout_project

    project = _path(arguments["project"])
    output = _path(arguments["output"])
    drc = os.getenv("EDAQ_KLAYOUT_EXECUTABLE") if arguments.get("run_drc") else None
    if arguments.get("run_drc") and not drc:
        raise _AgentToolError("Set EDAQ_KLAYOUT_EXECUTABLE before requesting process DRC")
    output.mkdir(parents=True, exist_ok=False)
    report = build_layout_project(project, arguments["profile"], output, drc_executable=drc)
    return {
        "output": str(output),
        "report_path": str(output / "project-report.json"),
        "report": report,
    }


def _layout_verify(arguments: dict[str, Any]) -> dict[str, Any]:
    from edaq.layout.extracted_connectivity import verify_exported_connectivity

    directory = _path(arguments["directory"])
    output_format = arguments.get("format", "gds")
    manifest_path = _path(str(directory / "connectivity-check.json"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for spec in manifest["dies"].values():
        path = _path(str(directory / spec["files"][output_format]))
        if not path.is_relative_to(directory):
            raise _AgentToolError("Connectivity masks must be inside the build directory")
    return verify_exported_connectivity(directory, format=output_format)


def _circuit_solve(arguments: dict[str, Any]) -> dict[str, Any]:
    from edaq.equivalent_circuit import CircuitElement, CircuitModel, calculate_equivalent_circuit
    from edaq.interfaces.analysis import Quantity

    elements = [
        CircuitElement(**{**item, "value": Quantity(**item["value"])})
        for item in arguments["elements"]
    ]
    model = CircuitModel(
        arguments["name"],
        tuple(arguments["node_names"]),
        tuple(elements),
        offset_charge=arguments.get("offset_charge", 0.0),
    )
    return asdict(calculate_equivalent_circuit(circuit=model, options=arguments.get("options")))


def _em_solve(arguments: dict[str, Any]) -> dict[str, Any]:
    from dataclasses import replace

    from edaq.electromagnetics import (
        AnsysBackend,
        COMSOLBackend,
        EMService,
        PalaceBackend,
        simulate_electromagnetics,
    )
    from edaq.electromagnetics._plate_pair import plate_model

    backend = arguments["backend"]
    output = _path(arguments["output"])
    design, study = plate_model(arguments.get("mesh_um", 80) * 1e-6)
    solver: COMSOLBackend | PalaceBackend | AnsysBackend
    if backend == "comsol":
        solver = COMSOLBackend(output)
    elif backend == "palace":
        command = json.loads(os.getenv("EDAQ_AGENT_PALACE_COMMAND_JSON", '["palace"]'))
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(part, str) and part for part in command)
        ):
            raise _AgentToolError(
                "Set EDAQ_AGENT_PALACE_COMMAND_JSON to a nonempty JSON command list"
            )
        solver = PalaceBackend(output, command=command)
    else:
        version = os.getenv("EDAQ_AGENT_ANSYS_VERSION")
        solver = AnsysBackend(output, version=version, non_graphical=version != "2022.1")
        study = replace(study, tolerance=0.01, adaptive_passes=12)
    output.mkdir(parents=True, exist_ok=False)
    result = simulate_electromagnetics(design, study=study, service=EMService([solver]))
    return {**asdict(result), "template": arguments["template"], "output": str(output)}


def _geosynth_plan(arguments: dict[str, Any]) -> dict[str, Any]:
    from edaq.layout.geosynth import plan_geosynth

    dimensions = (
        "width",
        "gap",
        "radius",
        "min_space",
        "pad_pitch",
        "corner_clearance",
        "grid_step",
    )
    options = {
        key: arguments[key]
        for key in (*dimensions, "pad_stub", "lane_spacing", "centerline_clearance")
        if key in arguments
    }
    obstacles = {k: wkt.loads(v) for k, v in arguments.get("obstacles", {}).items()}
    targets = [
        {
            key: tuple(value) if key in {"point", "access"} else value
            for key, value in target.items()
        }
        for target in arguments["targets"]
    ]
    return dict(
        plan_geosynth(
            targets,
            tuple(arguments["bounds"]),
            obstacles=obstacles,
            pads=arguments.get("pads"),
            **options,
        )
    )


_IMPLEMENTATIONS = {
    "edaq_capabilities": lambda arguments: _capabilities(),
    "edaq_project_create": _project_create,
    "edaq_project_inspect": _project_inspect,
    "edaq_layout_build": _layout_build,
    "edaq_layout_verify": _layout_verify,
    "edaq_geosynth_plan": _geosynth_plan,
    "edaq_circuit_solve": _circuit_solve,
    "edaq_em_solve": _em_solve,
    "edaq_harness_plan": lambda args: harness(args, run=False),
    "edaq_harness_run": lambda args: harness(args, run=True),
}


def _object(properties, required=()):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _schema(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": _object(properties, required),
    }


def list_tools() -> list[dict[str, Any]]:
    """Return MCP-compatible declarations for the stable local operations."""
    string = {"type": "string", "minLength": 1}
    number = {"type": "number", "description": "Length in metres"}
    point = {"type": "array", "minItems": 2, "maxItems": 2, "items": number}
    target = _object(
        {
            "name": string,
            "point": point,
            "row": {"type": "integer"},
            "kind": string,
            "block": string,
            "access": point,
            "reference": {"type": "boolean"},
        },
        ["name", "point", "row"],
    )
    pad = _object(
        {
            "name": string,
            "edge": {"enum": ["left", "right", "top", "bottom"]},
            "index": {"type": "integer", "minimum": 0},
            "point": point,
            "target": string,
        },
        ["name", "edge", "index", "point", "target"],
    )
    branch = _object(
        {
            "kind": {"enum": ["C", "L", "J"]},
            "u": {"type": "integer", "minimum": 0},
            "v": {"type": "integer", "minimum": 0},
            "value": _object({"value": {"type": "number"}, "unit": string}, ["value", "unit"]),
            "flux": {"type": "number"},
        },
        ["kind", "u", "v", "value"],
    )
    declarations = [
        _schema("edaq_capabilities", "Inspect EDA-Q and local PDK/solver capabilities.", {}, []),
        _schema(
            "edaq_project_create",
            "Validate and save a new portable layout project. Include name, schema_version, topology and profiles.",
            {
                "project": string,
                "document": _object(
                    {
                        "name": string,
                        "schema_version": {"enum": [1, 2]},
                        "topology": {"type": "object"},
                        "profiles": {"type": "object", "minProperties": 1},
                    },
                    ["name", "schema_version", "topology", "profiles"],
                ),
            },
            ["project", "document"],
        ),
        _schema(
            "edaq_project_inspect",
            "Read a portable EDA-Q project without building it.",
            {"project": string},
            ["project"],
        ),
        _schema(
            "edaq_layout_build",
            "Build and independently verify a project profile.",
            {
                "project": string,
                "profile": string,
                "output": {**string, "description": "New directory inside the agent workspace"},
                "run_drc": {"type": "boolean"},
            },
            ["project", "profile", "output"],
        ),
        _schema(
            "edaq_layout_verify",
            "Read back GDS or OASIS connectivity from a built project.",
            {"directory": string, "format": {"enum": ["gds", "oas"]}},
            ["directory"],
        ),
        _schema(
            "edaq_geosynth_plan",
            "Run library-neutral GeoSynth planar routing on targets and WKT keepouts.",
            {
                "targets": {"type": "array", "items": target, "minItems": 1},
                "bounds": {"type": "array", "minItems": 4, "maxItems": 4, "items": number},
                "width": number,
                "gap": number,
                "radius": number,
                "min_space": number,
                "pad_pitch": number,
                "corner_clearance": number,
                "grid_step": number,
                "pad_stub": number,
                "lane_spacing": number,
                "centerline_clearance": number,
                "pads": {"type": "array", "items": pad},
                "obstacles": {"type": "object", "additionalProperties": string},
            },
            [
                "targets",
                "bounds",
                "width",
                "gap",
                "radius",
                "min_space",
                "pad_pitch",
                "corner_clearance",
                "grid_step",
            ],
        ),
        _schema(
            "edaq_circuit_solve",
            "Solve a lumped equivalent circuit. Specify ground as node 0 and islands as 1..N. Use explicit units such as fF, nH, and GHz (EJ/h).",
            {
                "name": string,
                "node_names": {"type": "array", "items": string, "minItems": 1},
                "elements": {"type": "array", "items": branch, "minItems": 1},
                "offset_charge": {"type": "number"},
                "options": {"type": "object"},
            },
            ["name", "node_names", "elements"],
        ),
        _schema(
            "edaq_em_solve",
            "Run a native electrostatic capacitance solve of the two-die plate-pair reference template. Returns units, request identity and native artifacts on completion.",
            {
                "template": {"const": "plate_pair"},
                "backend": {"enum": ["comsol", "palace", "ansys"]},
                "output": string,
                "mesh_um": {"type": "number", "minimum": 30, "maximum": 160, "default": 80},
            },
            ["template", "backend", "output"],
        ),
    ]
    operations = declarations[1:]
    target_quantity = _object(
        {
            "value": {"type": "number"},
            "unit": string,
            "tolerance": {
                "type": "number",
                "minimum": 0,
                "description": "Absolute tolerance in the target unit",
            },
        },
        ["value", "unit", "tolerance"],
    )
    for name, description in (
        (
            "edaq_harness_plan",
            "Preview local experience, suggested repairs and verifier order without executing or learning.",
        ),
        (
            "edaq_harness_run",
            "Execute a domain tool once, verify its outputs and learn locally. Inspect result.passed, findings and run_id even on failure.",
        ),
    ):
        declaration = _schema(
            name,
            description,
            {
                "tool": {"enum": [op["name"] for op in operations]},
                "arguments": {"type": "object", "description": "Input of the selected domain tool"},
                "context": {
                    **string,
                    "description": "Optional isolation key, e.g. process or solver revision",
                },
                "retry_of": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                "targets": {
                    "type": "object",
                    "minProperties": 1,
                    "additionalProperties": target_quantity,
                },
            },
            ["tool", "arguments"],
        )
        declaration["inputSchema"]["allOf"] = [
            {
                "if": {"properties": {"tool": {"const": op["name"]}}},
                "then": {"properties": {"arguments": op["inputSchema"]}},
            }
            for op in operations
        ]
        declarations.append(declaration)
    return declarations


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call a registered operation and return a structured, JSON-safe result.

    A Harness verification failure includes both an error and the executed
    checks, findings and run identifier under result.
    """
    try:
        schema = next((item for item in list_tools() if item["name"] == name), None)
        if schema is None:
            raise _AgentToolError(
                f"Unknown EDA-Q tool {name!r}. List tools to discover available names."
            )
        args = {} if arguments is None else arguments
        json.dumps(args, allow_nan=False)
        Draft202012Validator(schema["inputSchema"]).validate(args)
        value = _IMPLEMENTATIONS[name](args)
        value = json.loads(json.dumps(value, allow_nan=False))
        if name == "edaq_harness_run" and not value["passed"]:
            return {
                "schema_version": 1,
                "ok": False,
                "tool": name,
                "result": value,
                "error": {
                    "type": "VerificationError",
                    "message": "Failed checks: " + ", ".join(value["findings"]),
                },
            }
        return {"schema_version": 1, "ok": True, "tool": name, "result": value}
    except (
        ValidationError,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        sqlite3.Error,
        ImportError,
        PintError,
        GEOSException,
    ) as exc:
        message = exc.message if isinstance(exc, ValidationError) else str(exc)
        return {
            "schema_version": 1,
            "ok": False,
            "tool": name,
            "error": {"type": type(exc).__name__, "message": message},
        }
