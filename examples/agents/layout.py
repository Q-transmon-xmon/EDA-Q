"""Build a six-qubit example through the agent API and verify both mask formats."""

import json
import os
from pathlib import Path
from tempfile import mkdtemp

from edaq.agent import call_tool


def request(tool, **arguments):
    response = call_tool(tool, arguments)
    if not response["ok"]:
        raise RuntimeError(response["error"])
    return response["result"]


def main():
    # Use a new workspace for each run. Do not write results into the checkout.
    root = Path.home() / "edaq-examples"
    root.mkdir(exist_ok=True)
    workspace = Path(mkdtemp(prefix="agent-layout-", dir=root))
    os.environ["EDAQ_AGENT_WORKSPACE"] = str(workspace)
    print("Workspace", workspace)
    capabilities = request("edaq_capabilities")
    print("Backends", capabilities["project_backends"])
    example = Path(__file__).resolve().parents[1] / "projects" / "grid_2x3.json"
    document = json.loads(example.read_text(encoding="utf-8"))
    document["profiles"]["reference"] = {
        "backend": "reference",
        "pitch_m": 0.003,
        "model": "test.island",
        "coupler": "floating_bridge",
    }
    project = "grid.json"
    created = request("edaq_project_create", project=project, document=document)
    result = request("edaq_layout_build", project=project, profile="reference", output="layout")
    report = result["report"]
    if not report["passed"] or report["project_revision"] != created["project_revision"]:
        raise RuntimeError(result["report_path"])
    print("Project revision", report["project_revision"])
    for fmt in ("gds", "oas"):
        check = request("edaq_layout_verify", directory="layout", format=fmt)
        if not check["passed"]:
            raise RuntimeError(check)
        print(fmt, "connectivity passed", check["connectivity_revision"])


if __name__ == "__main__":
    main()
