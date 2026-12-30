"""Real Qt actions and out-of-process jobs, without native EM licenses."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_desktop_study(tmp_path):
    pytest.importorskip("PySide6")
    pytest.importorskip("klayout.db")
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONUTF8": "1",
            "EDAQ_STATE_DIR": str(tmp_path),
            "EDAQ_AGENT_WORKSPACE": str(tmp_path),
            "EDAQ_AGENT_PALACE_COMMAND_JSON": json.dumps([str(tmp_path / "missing")]),
        },
        capture_output=True,
        timeout=240,
        encoding="utf8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _exercise(directory):
    import time
    import traceback

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from edaq.desktop._document import Document, make_project
    from edaq.desktop._window import create

    app, w = create()
    ed = w.editor
    errors = []
    sys.excepthook = lambda *args: errors.append("".join(traceback.format_exception(*args)))
    ed.warn = errors.append
    QMessageBox.warning = lambda *args: errors.append(str(args[-1]))
    w.show()
    ed.replace_document(Document(make_project(rows=2, columns=2)))
    original = ed.doc.project.document

    def wait():
        start = time.monotonic()
        while ed.job:
            QTest.qWait(40)
            assert time.monotonic() - start < 80
        app.processEvents()
        assert not errors, errors

    w.study_action.trigger()
    wait()
    d = ed.study
    assert d.isVisible() and d.name == "Q00"
    d.tune.click()
    assert ed.job and not d.controls.isEnabled()
    wait()
    assert d.trials_table.rowCount() >= 2 and d.check.isEnabled() and not d.adopt.isEnabled()
    best = d.report["run"]["best"]
    d.check.click()
    wait()
    assert d.adopt.isEnabled() and not d.shape.proposed.isEmpty()
    validated = d.validated[0]
    assert ed.doc.project.document == original
    d.adopt.click()
    app.processEvents()
    assert ed.study is None and w.data["layout_revision"] == validated["layout"]
    assert ed.doc.spec["devices"]["Q00"]["options"]["island_width"] == pytest.approx(
        best["parameters"]["width"] * 1e-6
    )
    ed.research()
    assert ed.study.settings()["cap_ff"] == pytest.approx(best["cap_ff"], abs=0.0001)
    assert "estimated_from" in ed.study.cap_source
    ed.study.solve.click()
    wait()
    assert ed.study.report["comparison"]["shift_mhz"] == pytest.approx(0, abs=0.01)
    assert ed.study.compare_text.isVisible()
    ed.history()
    assert ed.doc.project.document == original and not ed.doc.dirty and not w.data["size"]
    ed.history(True)
    assert ed.doc.dirty
    ed.history()
    ed.research()
    wait()
    d = ed.study
    proposal = directory / "agent.json"
    QFileDialog.getSaveFileName = lambda *args: (str(proposal), "")
    QFileDialog.getOpenFileName = lambda *args: (str(proposal), "")
    d.export_task()
    packet = json.loads(proposal.read_text(encoding="utf8"))
    packet["proposals"] = [
        {"design_variables": {"width": {"proposed": 545}}, "rationale": "test suggestion"}
    ]
    proposal.write_text(json.dumps(packet), encoding="utf8")
    d.method.setCurrentIndex(1)
    d.tune.click()
    wait()
    assert d.trials_table.rowCount() == 2 and "test suggestion" in d.reason.text()
    d.check.click()
    wait()
    d.inputs["goal"].setValue(5.1)
    assert d.validated is None and not d.adopt.isEnabled() and d.trials_table.rowCount() == 0
    d.tab(1)
    d.run("prepare")
    wait()
    assert d.em["status"] == "prepared" and not d.transfer.isEnabled()
    d.run("solve")
    wait()
    assert d.em is None and d.matrix.rowCount() == 0
    assert "BackendUnavailable" in d.message.text()
    assert (d.records[-1][0] / "failure.json").exists()
    d.run("prepare")
    ed.cancel_job()
    wait()
    assert d.em is None and d.records[-1][1]["cancelled"]
    w.select("C000")
    ed.research()
    d = ed.study
    assert d.name == "C000" and not d.tabs[0].isEnabled() and d.pages.currentIndex() == 1
    d.run("prepare")
    ed.apply_change(lambda: ed.doc.parameters("Q00", {"island_width": 470e-6}))
    ed.history()
    wait()
    assert ed.study is None and not w.data["size"] and ed.doc.project.document == original
    assert not errors, errors
    w.close()


if __name__ == "__main__":
    _exercise(Path(sys.argv[1]))
