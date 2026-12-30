"""Exercise the reference review independently of external device libraries."""

import hashlib
import json
import os
import time
from copy import deepcopy

import pytest


def test_q36_review(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("EDAQ_STATE_DIR", str(tmp_path))
    pytest.importorskip("PySide6")
    pytest.importorskip("klayout.db")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog

    from edaq.desktop import _q36
    from edaq.desktop._window import create

    app, w = create(safe_mode=True)
    original = deepcopy(w.editor.doc.project.document)
    w.q36_action.trigger()
    study = w.reference_study

    def idle():
        deadline = time.monotonic() + 100
        while study.task is not None:
            assert time.monotonic() < deadline, study.status.text()
            time.sleep(0.02)
            app.processEvents()
        assert study.data, study.status.text()

    idle()
    assert len(study.paths) == 174
    assert len(study.data["edges"]) == 60
    pos = study.view.mapFromScene(QPointF(50, 50))
    QTest.mouseClick(study.view.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert study.qubit.currentText() == "Q15"
    study.qubit.setCurrentText("Q14")
    study.run.click()
    assert "4.893390" in study.result_label.text()
    study.run.click()
    study.run.click()
    assert study.point[1] == pytest.approx(4.55, abs=1e-6)
    study.target.setValue(10)
    study.run.click()
    assert study.point is None and "超出" in study.result_label.text()
    study.tabs[3].click()
    study.order.setCurrentIndex(1)
    assert "Q14" in study.details.text()
    for i in range(2, 6):
        study.order.setCurrentIndex(i)
        assert len(study.data["readouts"][i - 2]) == 36
    assert "146.246" in study.result_label.text()
    w.preferences.change("language", "en")
    w.preferences.change("theme", "light")
    assert study.heading.text() == "Readout comparison"
    study.tabs[4].click()
    assert "3307" in study.result_label.text()
    study.tabs[5].click()
    assert "89" in study.details.text()
    study.tabs[6].click()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    study.run.click()
    idle()
    out = tmp_path / "Q36-FlipChip-V1"
    assert len(list(out.rglob("*.oas"))) == len(list(out.rglob("*.gds"))) == 3
    info = json.loads((out / "reference-subset.json").read_bytes())
    assert not info["fabrication_released"]
    for name, digest in info["files_sha256"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    with pytest.raises(FileExistsError):
        _q36.export_reference(tmp_path)
    assert study.close() and not study.isVisible()
    w.q36_action.trigger()
    assert w.reference_study is study
    assert w.editor.doc.project.document == original
    w.preferences.change("language", "zh")
    w.preferences.change("theme", "dark")
    assert study.isVisible() and callable(study.metric)
    assert study.close() and w.close()


def test_reference_drc():
    exe = os.getenv("EDAQ_KLAYOUT_EXECUTABLE")
    if not exe:
        pytest.skip("Set EDAQ_KLAYOUT_EXECUTABLE for native screening")
    pytest.importorskip("klayout.db")
    from edaq.desktop._q36 import screen_reference

    result = screen_reference(exe)
    assert result["carrier"] == {"BASE_WIDTH": 89}
    assert "qubit" in result
