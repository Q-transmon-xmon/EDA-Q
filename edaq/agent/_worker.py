"""Isolate native stdout from the JSON CLI and MCP transports."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .tools import call_tool

_NATIVE_TOOLS = {"edaq_layout_build", "edaq_layout_verify", "edaq_em_solve"}


def invoke(name, arguments):
    if name not in _NATIVE_TOOLS:
        return call_tool(name, arguments)
    with TemporaryDirectory(prefix="edaq-tool-") as temporary:
        path = Path(temporary) / "result.json"
        worker = subprocess.run(
            [sys.executable, "-m", "edaq.agent._worker", str(path)],
            input=json.dumps({"name": name, "arguments": arguments}).encode("utf-8"),
            stdout=2,
            stderr=2,
            check=False,
        )
        if worker.returncode == 0 and path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return {
        "schema_version": 1,
        "ok": False,
        "tool": name,
        "error": {
            "type": "WorkerError",
            "message": f"Native tool worker exited with code {worker.returncode}. See stderr.",
        },
    }


if __name__ == "__main__":
    request = json.load(sys.stdin.buffer)
    result = call_tool(request["name"], request["arguments"])
    Path(sys.argv[1]).write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
