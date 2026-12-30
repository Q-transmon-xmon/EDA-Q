"""Consolidation, verifier feedback, transport isolation and physical checks."""

import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

pytest.importorskip("jsonschema")

from edaq.agent import _worker, call_tool

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def task(tmp_path, monkeypatch):
    monkeypatch.setenv("EDAQ_AGENT_WORKSPACE", str(tmp_path))
    args = json.loads((ROOT / "examples/agents/lc.json").read_text(encoding="utf-8"))
    return {"tool": "edaq_circuit_solve", "arguments": args}


def _plan(task):
    return call_tool("edaq_harness_plan", task)["result"]


def _run(task):
    reply = call_tool("edaq_harness_run", task)
    assert reply["ok"] is reply["result"]["passed"]
    return reply["result"]


def test_feedback_reorders_adds_and_retires_probe(task, tmp_path):
    assert _plan(task)["check_order"][0] == "nodes"
    assert call_tool(task["tool"], task["arguments"])["ok"]
    assert not (tmp_path / ".edaq").exists()
    cap = task["arguments"]["elements"][0]["value"]
    cap["unit"] = "nH"
    failed = _run(task)
    assert failed["execution"] is None and "units" in failed["findings"]
    assert "lc_reference" in failed["skipped"]
    cap["unit"] = "fF"
    retry = _run({**task, "retry_of": failed["run_id"]})
    assert list(retry["checks"])[0] == "units"
    assert retry["checks"]["unit_invariance"] and retry["checks"]["lc_reference"]
    assert len(retry["evidence_digest"]) == 64
    assert retry["repair"]["changes"]["units"]["to"]["C"] == "fF"
    task["arguments"]["name"] = "renamed"
    task["arguments"]["elements"].reverse()
    assert _run(task)["passed"]
    assert _plan(task)["playbook"][0]["status"] == "candidate"
    cap["value"] = 105
    assert _run(task)["passed"]
    for _ in range(2):
        assert _run(task)["passed"]
    preview = _plan(task)
    assert preview["risk"] == {} and "unit_invariance" not in preview["check_order"]
    assert preview["playbook"][0]["distinct_cases"] == 2
    assert len(preview["playbook"][0]["evidence_digest"]) == 64
    cap["unit"] = "nH"
    assert _plan(task)["suggestion"]["review_changes"]["units"]["to"]["C"] == "fF"
    assert cap["unit"] == "nH"


def test_failed_physical_check_withdraws_experience(task, monkeypatch):
    assert _run(task)["passed"]
    task["arguments"]["elements"][0]["value"]["value"] = 98
    assert _run(task)["passed"]
    assert _plan(task)["playbook"][0]["status"] == "verified"
    spoof = call_tool(task["tool"], task["arguments"])
    spoof["result"]["outputs"]["mode.1"]["value"] *= 1.01
    monkeypatch.setattr(_worker, "invoke", lambda *_: spoof)
    bad = _run(task)
    assert bad["execution"]["ok"] and not bad["checks"]["lc_reference"]
    assert _plan(task)["playbook"] == []
    assert "unit_invariance" in _plan(task)["check_order"]


def test_target_conversion_and_failure_scope(task):
    target = {"mode.1": {"value": 5032.92, "unit": "MHz", "tolerance": 0.01}}
    req = {**task, "targets": target}
    first = _run(req)
    assert first["checks"]["targets"]
    assert not call_tool("edaq_harness_run", {**req, "retry_of": first["run_id"]})["ok"]
    target["mode.1"]["value"] = 4900
    bad = _run(req)
    assert not bad["passed"] and list(bad["findings"]) == ["targets"]
    assert not call_tool("edaq_harness_run", {**task, "retry_of": bad["run_id"]})["ok"]
    assert _plan(task)["history_size"] == 0
    assert _plan(req)["check_order"][3] == "targets"


def test_journal_limits_payload_and_scopes(task, tmp_path, monkeypatch):
    secret = "confidential_design_927"
    task["arguments"]["name"] = task["context"] = secret
    task["arguments"]["elements"][0]["value"]["unit"] = secret
    failed = _run(task)
    assert not failed["passed"]
    assert secret.encode() not in (tmp_path / ".edaq/experience.sqlite3").read_bytes()
    assert _plan({**task, "context": "different"})["history_size"] == 0
    monkeypatch.setenv("EDAQ_AGENT_WORKSPACE", str(tmp_path / "another"))
    assert _plan(task)["history_size"] == 0


def test_concurrent_first_writers(task):
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = {row["run_id"] for row in pool.map(_run, [task] * 10)}
    assert None not in ids and len(ids) == 10
    assert _plan(task)["history_size"] == 10


def test_validation_does_not_learn(task):
    for change in ({"tool": "edaq_harness_run"}, {"arguments": {}}, {"passed": True}):
        assert not call_tool("edaq_harness_run", {**task, **change})["ok"]
    assert not _plan(task)["history_size"]


def test_geosynth_replay_on_failure(task):
    args = {
        "targets": [{"name": "Q0", "point": [0, 0], "row": 0}],
        "bounds": [-0.003, -0.003, 0.003, 0.003],
        "width": 10e-6,
        "gap": 6e-6,
        "radius": 50e-6,
        "min_space": 8e-6,
        "pad_pitch": 200e-6,
        "corner_clearance": 300e-6,
        "grid_step": 100e-6,
    }
    req = {"tool": "edaq_geosynth_plan", "arguments": args}
    bad = _run({**req, "arguments": {**args, "centerline_clearance": 1e-6}})
    assert not bad["checks"]["execution"]
    assert _run({**req, "retry_of": bad["run_id"]})["checks"]["route_replay"]


def test_native_gates_and_process_scope(task, monkeypatch, tmp_path):
    result = {
        "format": "gds",
        "passed": False,
        "issues": ["open"],
        "geometry_revision": "1",
        "connectivity_revision": "2",
    }
    monkeypatch.setattr(_worker, "invoke", lambda *_: {"ok": True, "result": result})
    req = {"tool": "edaq_layout_verify", "arguments": {"directory": "build"}}
    (tmp_path / "build").mkdir()
    report = tmp_path / "build/project-report.json"
    report.write_text('{"pdk_revision":"v1"}')
    assert not _run(req)["checks"]["connectivity"]
    assert "paired_masks" in _plan(req)["check_order"]
    report.write_text('{"pdk_revision":"v2"}')
    assert _plan(req)["history_size"] == 0
    result.update(
        backend="comsol",
        template="plate_pair",
        request_id="1",
        evidence={"directory": "build", "project": "missing.mph", "study": "capacitance"},
        outputs={"C.1.1": {"value": 20, "unit": "fF"}},
    )
    em = {
        "tool": "edaq_em_solve",
        "arguments": {"backend": "comsol", "template": "plate_pair", "output": "build"},
    }
    assert not _run(em)["checks"]["native_evidence"]
    assert not _plan({**em, "arguments": {**em["arguments"], "backend": "palace"}})["history_size"]


def test_cli_failure_repaired_in_another_process(task):
    def cli(args, expected):
        response = subprocess.run(
            [sys.executable, "-m", "edaq.agent.cli", "call", "edaq_harness_run", "--input", "-"],
            input=json.dumps(args),
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=45,
        )
        assert response.returncode == expected, response.stderr
        return json.loads(response.stdout)["result"]

    cap = task["arguments"]["elements"][0]["value"]
    cap["unit"] = "nH"
    bad = cli(task, 1)
    cap["unit"] = "fF"
    fixed = cli({**task, "retry_of": bad["run_id"]}, 0)
    assert fixed["checks"]["unit_invariance"]
    assert _plan(task)["history_size"] == 2


def test_mcp_reuses_local_experience(task):
    pytest.importorskip("mcp")
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    assert _run(task)["passed"]

    async def run():
        startup = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-m", "edaq.agent.cli", "mcp"],
            cwd=ROOT,
            env={"EDAQ_AGENT_WORKSPACE": os.environ["EDAQ_AGENT_WORKSPACE"]},
        )
        async with stdio_client(startup) as (incoming, outgoing):
            async with ClientSession(incoming, outgoing) as client:
                await client.initialize()
                result = await client.call_tool("edaq_harness_plan", task)
                assert result.structuredContent["result"]["history_size"] == 1
                task["arguments"]["elements"][0]["value"]["unit"] = "nH"
                failed = await client.call_tool("edaq_harness_run", task)
                assert failed.isError and failed.structuredContent["result"]["run_id"]

    asyncio.run(asyncio.wait_for(run(), timeout=60))
    assert _plan(task)["risk"]["units"] == 1
