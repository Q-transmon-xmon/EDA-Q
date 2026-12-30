"""Check the shared contract, the installed protocol and physical result."""

import asyncio
import json
import math
import sys
from pathlib import Path

import pytest

pytest.importorskip("jsonschema")

from edaq.agent import call_tool, list_tools

ROOT = Path(__file__).resolve().parents[2]


def test_circuit_units_and_reference():
    circuit = json.loads((ROOT / "examples/agents/lc.json").read_text(encoding="utf-8"))
    result = call_tool("edaq_circuit_solve", circuit)
    assert result["ok"], result
    mode = result["result"]["outputs"]["mode.1"]
    assert mode["unit"] == "GHz"
    assert mode["value"] == pytest.approx(1e-9 / (2 * math.pi * math.sqrt(1e-21)))
    circuit["elements"][0]["value"]["unit"] = "nH"
    assert not call_tool("edaq_circuit_solve", circuit)["ok"]


def test_new_project_and_workspace_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("EDAQ_AGENT_WORKSPACE", str(tmp_path))
    project = "designs/new.json"
    doc = json.loads((ROOT / "examples/projects/grid_2x3.json").read_text(encoding="utf-8"))
    args = {"project": project, "document": doc}
    submitted = call_tool("edaq_project_create", args)
    assert submitted["ok"], submitted
    assert submitted == {
        **call_tool("edaq_project_inspect", {"project": project}),
        "tool": "edaq_project_create",
    }
    assert submitted["result"]["nodes"] == 6
    assert not call_tool("edaq_project_create", args)["ok"]
    assert not call_tool("edaq_project_create", {**args, "project": "../outside.json"})["ok"]
    assert not call_tool("edaq_layout_build", {"drc_executable": "anything"})["ok"]


def test_standalone_geosynth():
    result = call_tool(
        "edaq_geosynth_plan",
        {
            "targets": [{"name": "Q0", "point": [0, 0], "row": 0}],
            "bounds": [-0.003, -0.003, 0.003, 0.003],
            "width": 10e-6,
            "gap": 6e-6,
            "radius": 50e-6,
            "min_space": 8e-6,
            "pad_pitch": 200e-6,
            "corner_clearance": 300e-6,
            "grid_step": 100e-6,
        },
    )
    assert result["ok"], result
    assert result["result"]["constraints"]["geometry_passed"]


def test_mcp_sdk_stdio_matches_same_registry():
    pytest.importorskip("mcp")
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def run():
        startup = StdioServerParameters(
            command=sys.executable, args=["-B", "-m", "edaq.agent.cli", "mcp"], cwd=ROOT
        )
        async with stdio_client(startup) as (incoming, outgoing):
            async with ClientSession(incoming, outgoing) as client:
                handshake = await client.initialize()
                assert handshake.serverInfo.name == "edaq"
                tools = await client.list_tools()
                assert {t.name: t.inputSchema for t in tools.tools} == {
                    t["name"]: t["inputSchema"] for t in list_tools()
                }
                args = {"project": "examples/projects/grid_2x3.json"}
                result = await client.call_tool("edaq_project_inspect", args)
                assert result.structuredContent == call_tool("edaq_project_inspect", args)
                assert not result.isError
                invalid = await client.call_tool("edaq_project_inspect", {"other": 1})
                assert invalid.isError and invalid.structuredContent["ok"] is False

    asyncio.run(asyncio.wait_for(run(), timeout=60))
