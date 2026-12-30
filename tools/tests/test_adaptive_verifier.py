"""Exercise real pytest collection and execution across successive feedback rounds."""

import os
import subprocess
import sys
from pathlib import Path

from edaq.agent._experience import append, journal_path

ROOT = Path(__file__).resolve().parents[2]


def test_adaptive_feedback_never_deselects_or_learns_from_skips(tmp_path):
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    log = tmp_path / "order.txt"
    for name in ("baseline", "equivalent_circuit", "unstable"):
        (tmp_path / f"test_{name}.py").write_text(
            f"""import os, pytest
def test_order():
    with open(os.environ['ORDER_LOG'], 'a') as log:
        print('{name}', file=log)
    if '{name}' == 'unstable':
        if os.environ['STEP'] == 'skip':
            pytest.skip('unavailable')
        assert os.environ['STEP'] != 'fail'
""",
            encoding="utf-8",
        )

    def run(step):
        log.write_text("", encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "tools.adaptive_verifier",
                "-c",
                str(tmp_path / "pytest.ini"),
                "-q",
                str(tmp_path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=45,
            env=dict(
                os.environ,
                STEP=step,
                ORDER_LOG=str(log),
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                EDAQ_AGENT_WORKSPACE=str(tmp_path),
            ),
        )
        assert result.returncode == int(step == "fail"), result.stdout + result.stderr
        order = log.read_text().splitlines()
        assert sorted(order) == ["baseline", "equivalent_circuit", "unstable"]
        return order

    append(journal_path(tmp_path), "edaq_circuit_solve", "test-scope", {"passed": False})
    assert run("fail")[0] == "equivalent_circuit"
    assert run("skip")[0] == "unstable"
    assert run("fix")[0] == "unstable"
    assert run("pass")[0] == "unstable"
    append(journal_path(tmp_path), "edaq_circuit_solve", "test-scope", {"passed": False})
    assert run("pass")[:2] == ["equivalent_circuit", "unstable"]
