"""Exercise the installed Qt binding in a private process, including real layout jobs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_native_editor(tmp_path):
    pytest.importorskip("PySide6")
    pytest.importorskip("klayout.db")
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONUTF8": "1",
            "EDAQ_STATE_DIR": str(tmp_path),
            "PYTHONPATH": str(ROOT),
        },
        capture_output=True,
        timeout=300,
        check=False,
        encoding="utf8",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _exercise(directory):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from edaq.desktop._document import Document, make_project
    from edaq.desktop._window import create

    app, w = create()
    errors = []

    def fail(exc_type, exc, tb):
        import traceback

        errors.append("".join(traceback.format_exception(exc_type, exc, tb)))

    sys.excepthook = fail
    w.editor.warn = errors.append
    QMessageBox.warning = lambda *args: errors.append(str(args[-1]))
    w.resize(1440, 900)
    w.show()
    app.processEvents()
    c = w.canvas

    def click(x, y):
        pt = c.xf().map(QPointF(x * 3000, y * 3000))
        QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=pt.toPoint())
        app.processEvents()
        assert not errors, errors

    def wait():
        import time

        deadline = time.monotonic() + 85
        while w.editor.job and time.monotonic() < deadline:
            QTest.qWait(25)
        assert not w.editor.job and not errors, errors

    w.focus_search()
    QTest.keyClicks(w.search, "Q08NE")
    assert w.search.text() == "Q08NE" and c.tool == "pick"
    w.editor.replace_document(Document(make_project(rows=2, columns=2)))
    assert not w.search.text() and not errors
    QTest.mouseClick(w.tools["add"], Qt.MouseButton.LeftButton)
    click(2, 1)
    assert "Q04" in c.nodepos
    QTest.mouseClick(w.tools["connect"], Qt.MouseButton.LeftButton)
    click(1, 1)
    click(2, 1)
    assert len(c.edges) == 5
    w.cancel()
    click(1.5, 1)
    assert c.selected == "C004"
    w.editor.delete_selected()
    assert len(c.edges) == 4
    w.editor.history()
    assert len(c.edges) == 5
    w.editor.history(True)
    assert len(c.edges) == 4
    click(2, 1)
    w.editor.delete_selected()
    assert len(c.nodepos) == 4
    p = c.xf().map(c.nodepos["Q00"]).toPoint()
    q = c.xf().map(QPointF(-3000, 0)).toPoint()
    QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=p)
    QTest.mouseMove(c, q)
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=q)
    assert c.nodepos["Q00"].x() == -3000
    w.editor.history()
    w.editor.apply_change(lambda: w.editor.doc.parameters("Q00", {"island_width": 480e-6}))
    path = directory / "双片工程.json"
    QFileDialog.getSaveFileName = lambda *args: (str(path), "")
    assert w.editor.save()
    expected = w.editor.doc.project.document
    w.open_path(path)
    assert w.editor.doc.project.document == expected
    w.editor.start_job()
    w.editor.edit("delete", "C001")
    wait()
    assert not w.data["size"] and not w.export_action.isEnabled()
    w.editor.history()
    w.editor.start_job()
    w.editor.cancel_job()
    wait()
    assert not w.data["size"]
    QTest.mouseClick(w.build_button, Qt.MouseButton.LeftButton)
    wait()
    assert c.mode == "layout" and c.items["Q00"]["attrs"]["island_width"] == 480
    assert w.export_action.isEnabled() and w.data["checks"]
    w.mode("graph")
    w.select("Q02")
    w.mode("layout")
    assert c.selected == "Q02"
    w.select("Q00_R")
    w.mode("graph")
    assert c.selected == "Q00"
    w.select("Q01_R")
    assert c.mode == "layout" and c.selected == "Q01_R"
    before = set(directory.iterdir())
    w.editor.start_job(directory)
    QTest.qWait(75)
    QTest.mouseClick(w.stop_button, Qt.MouseButton.LeftButton)
    wait()
    assert set(directory.iterdir()) == before and w.editor.last_output is None
    QFileDialog.getExistingDirectory = lambda *args: str(directory)
    QTest.mouseClick(w.export_button, Qt.MouseButton.LeftButton)
    wait()
    output = Path(w.editor.last_output)
    assert set(directory.iterdir()) - before == {output}
    import json

    report = json.loads((output / "project-report.json").read_text(encoding="utf8"))
    assert report["connectivity_passed"] and not report["fabrication_released"]
    assert len(list(output.glob("*.gds"))) == len(list(output.glob("*.oas"))) == 2
    assert not errors and not w.editor.doc.dirty

    # Independent verification in a separate process. No manufactured markers.
    import io
    import zipfile

    import klayout.db as db

    w.review_actions[0].trigger()
    wait()
    assert c.mode == "mask" and w.save_review.isEnabled()
    scene = w.review.scene
    assert scene.report["mask_match"] and scene.report["connectivity_passed"]
    assert scene.report["drc_status"] == "not_requested"
    assert not any(action.isEnabled() for action in w.drc_actions)
    assert not w.review.model.rows
    c.center(QPointF(2143.125, -610))
    w.review.frame.setCurrentIndex(2)
    assert c.cameras["mask"].center == QPointF(-2143.125, -610)
    w.review.frame.setCurrentIndex(0)
    assert c.cameras["mask"].center == QPointF(2143.125, -610)
    w.review.format.setCurrentIndex(1)
    assert scene.format == "gds"
    w.review.toggle_layer(0, False)
    assert 0 not in scene.visible
    w.review.toggle_layer(0, True)
    assert 0 in scene.visible
    # A change on an undeclared auxiliary layer must be detected even when DC nets pass.
    file = next(output.glob("*carrier.gds"))
    original = file.read_bytes()
    layout = db.Layout()
    layout.read(str(file))
    layer = layout.layer(999, 7)
    layout.top_cell().shapes(layer).insert(db.Box(1234000, 4000, 1244000, 9000))
    layout.write(str(file))
    changed = file.read_bytes()
    QFileDialog.getExistingDirectory = lambda *args: str(output)
    w.review_actions[1].trigger()
    wait()
    assert file.read_bytes() == changed
    assert not w.review.scene.report["mask_match"] and w.review.scene.report["connectivity_passed"]
    assert len(w.review.model.rows) == 2
    w.review.table.selectRow(0)
    item = w.review.scene.marker
    assert item["die"] == "carrier" and item["layer"] == "999/7"
    assert item["area_um2"] == 50
    assert item["bbox"] == [-1244.0, 4.0, -1234.0, 9.0]
    assert c.cameras["mask"].center == QPointF(-1239, 6.5)
    w.review.frame.setCurrentIndex(2)
    assert c.cameras["mask"].center == QPointF(1239, 6.5)
    w.review.search.setText("999/7")
    assert len(w.review.model.rows) == 2
    with zipfile.ZipFile(io.BytesIO(w.review.archive)) as archive:
        assert not json.loads(archive.read("review-report.json"))["mask_match"]
        assert archive.read(file.name) == changed
    file.write_bytes(original)
    w.repeat_action.trigger()
    wait()
    assert w.review.scene.report["mask_match"] and not w.review.model.rows
    assert "消失 2" in w.review.comparison
    with zipfile.ZipFile(io.BytesIO(w.review.archive)) as archive:
        assert len(json.loads(archive.read("comparison.json"))["disappeared"]) == 2
    notices = []
    w.editor.warn = notices.append
    QFileDialog.getExistingDirectory = lambda *args: str(directory / "missing")
    w.review_actions[1].trigger()
    wait()
    assert len(notices) == 1 and "未完成" in notices[0]
    assert not w.save_review.isEnabled() and w.review.scene is None
    assert c.mode == "layout"
    w.editor.warn = errors.append
    w.repeat_action.trigger()
    wait()
    assert c.mode == "mask" and w.review.scene.report["mask_match"]
    w.editor.apply_change(lambda: w.editor.doc.parameters("Q00", {"island_width": 470e-6}))
    assert not w.save_review.isEnabled() and not w.review.archive and w.review.scene is None
    w.editor.history()
    assert not w.editor.doc.dirty and not errors, errors
    w.open_structure()
    assert w.in_structure() and w.editor.job is None and w.structure.viewport is None
    assert "OpenGL" in w.structure.status.text()
    w.mode("graph")
    assert not w.in_structure() and c.mode == "graph"
    w.close()


if __name__ == "__main__":
    _exercise(Path(sys.argv[1]))
