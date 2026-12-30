"""Start two real editors in succession, simulating an abrupt exit of the first."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_recovery_and_presentation(tmp_path):
    pytest.importorskip("PySide6")
    pytest.importorskip("klayout.db")
    for stage in ("crash", "restore", "safe"):
        subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), stage, str(tmp_path)],
            cwd=ROOT,
            env={
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "EDAQ_STATE_DIR": str(tmp_path),
                "PYTHONPATH": str(ROOT),
                "PYTHONUTF8": "1",
                "EDAQ_AGENT_WORKSPACE": str(tmp_path),
            },
            check=True,
            timeout=160,
        )


def _exercise(stage, directory):
    from PySide6.QtCore import QPointF, QRect, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

    from edaq.desktop import _colors, _i18n
    from edaq.desktop._preferences import diagnostics, fit_screen
    from edaq.desktop._recovery import Recovery
    from edaq.desktop._window import create
    from edaq.desktop._workspace import screen_for

    if stage == "safe":
        app, safe = create(safe_mode=True)
        saved = {
            key: safe.preferences.settings.value(key)
            for key in ("language", "theme", "keys", "window/geometry", "window/docks")
        }
        assert _i18n.language == "zh" and _colors.theme == "dark"
        assert safe.build_action.shortcut().toString() == "F5"
        assert safe.preferences.settings.value("language") == "en"
        assert safe.preferences.settings.value("theme") == "light"
        assert safe.close()
        assert {key: safe.preferences.settings.value(key) for key in saved} == saved
        return

    app, w = create()
    if stage == "restore":
        assert w.preferences.workspace.restore()
    if stage != "restore":
        w.resize(1500, 900)
    w.show()
    app.processEvents()
    if stage == "restore":
        w.preferences.workspace.adjust()
        screen_area = w.screen().availableGeometry()
        assert screen_area.contains(w.frameGeometry())
        assert w.right.isHidden()
        dialog = QDialog(w)
        dialog.resize(360, 260)
        dialog.move(-5000, -5000)
        dialog.show()
        w.right.setFloating(True)
        w.right.show()
        w.right.move(-5000, -5000)
        app.processEvents()
        w.preferences.workspace.adjust()
        assert screen_area.contains(dialog.frameGeometry()), (
            dialog.isVisible(),
            dialog.isWindow(),
            w.isAncestorOf(dialog),
            dialog.frameGeometry(),
            screen_area,
        )
        assert screen_area.contains(w.right.frameGeometry())
        dialog.close()
        w.right.setFloating(False)
        w.right.hide()
    ed, prefs = w.editor, w.preferences
    errors = []
    ed.warn = errors.append
    QMessageBox.warning = lambda *a: errors.append(a[-1])
    source = directory / "原件.json"
    if stage == "crash":
        assert w.left.windowTitle() == "设计浏览器"
        ed.doc.save(source)
        ed.edit("delete", "C001")
        assert ed.recovery.path.is_file()
        assert not Recovery().candidates()
        ed.history()
        assert not ed.recovery.path.exists()
        ed.history(True)
        before = ed.doc.project.document
        camera = w.canvas.xf()
        prefs.choices["language", "en"].trigger()
        prefs.choices["theme", "light"].trigger()
        assert w.left.windowTitle() == "Design browser"
        assert w.canvas.xf() == camera and ed.doc.project.document == before and ed.doc.past
        assert "Build" in w.build_button.text()
        assert w.table.horizontalHeaderItem(0).text() == "Object"
        prefs.set_keys({"F5": "F10"})
        assert "F10" in w.build_button.toolTip()
        for invalid in ("F6", "A", "Esc", "Ctrl+S", ""):
            with pytest.raises(ValueError):
                prefs.set_keys({"F5": invalid})
        assert w.build_action.shortcut().toString() == "F10"
        assert ed.recovery.path.is_file() and not errors
        w.resize(1230, 810)
        w.move(80, 60)
        w.right.hide()
        app.processEvents()
        (directory / "geometry.txt").write_text(
            ",".join(map(str, w.geometry().getRect())), encoding="utf8"
        )
        prefs.workspace.save()
        os._exit(0)

    assert _i18n.language == "en" and _colors.theme == "light"
    assert w.build_action.shortcut().toString() == "F10"
    assert "F10" in w.build_button.toolTip()
    assert "KLayout" in diagnostics(w) and "Writable" in diagnostics(w)
    assert len(ed.recovery.candidates()) == 1
    QInputDialog.getItem = lambda *args: (args[3][0], True)
    original = source.read_bytes()
    ed.recovery.prompt(ed, startup=True)
    assert ed.doc.path is None and ed.doc.dirty and "C001" not in w.items
    assert ed.recovery.path.is_file() and not ed.recovery.candidates()
    QFileDialog.getSaveFileName = lambda *a: (str(directory / "copy.json"), "")
    assert ed.save() and source.read_bytes() == original
    assert not ed.recovery.path.exists()
    bad = ed.recovery.path.parent / "bad.json"
    bad.write_bytes(b"{")
    with pytest.raises(ValueError):
        ed.recovery.restore(bad, ed)
    assert bad.exists() and not ed.doc.dirty
    assert fit_screen(QRect(-900, 700, 500, 600), QRect(-1440, 0, 1440, 900)) == QRect(
        -900, 300, 500, 600
    )
    displays = [QRect(-1920, 0, 1920, 1080), QRect(0, 0, 2560, 1440)]
    assert screen_for(QRect(-1800, 120, 600, 500), displays) == 0
    assert screen_for(QRect(2100, 120, 600, 500), displays) == 1
    assert screen_for(QRect(-3100, 120, 400, 400), displays) == 0
    w.move(-5000, -5000)
    prefs.screen_removed()
    assert w.screen().availableGeometry().intersects(w.frameGeometry())

    def wait():
        deadline = time.monotonic() + 70
        while ed.job and time.monotonic() < deadline:
            QTest.qWait(25)
        assert not ed.job and not errors, errors

    w.activateWindow()
    QTest.qWait(80)
    w.canvas.setFocus()
    app.processEvents()
    QTest.keyClick(w.canvas, Qt.Key.Key_F10)
    assert ed.job
    wait()
    assert w.canvas.mode == "layout"
    w.select("Q00")
    ed.research()
    d = ed.study
    d.tune.click()
    wait()
    assert d.trials_table.rowCount() > 1
    assert "Local estimate" in d.reason.text()
    report = d.report
    w.language_button.click()
    w.theme_button.click()
    assert w.language_button.text() == "EN" and _colors.theme == "dark"
    assert "本地解析" in d.reason.text()
    assert d is ed.study and d.report is report
    assert "调优" in d.tabs[0].text()
    assert "生成" in w.build_button.text()
    assert d.trials_table.rowCount() > 1
    d.hide()
    ed.inspect_masks()
    wait()
    scene = w.review.scene
    archive = w.review.archive
    w.canvas.center(QPointF(237, -653))
    w.review.toggle_layer(0, False)
    prefs.change("theme", "light")
    prefs.change("language", "en")
    assert scene is w.review.scene and archive == w.review.archive
    assert 0 not in scene.visible and w.canvas.cameras["mask"].center == QPointF(237, -653)
    assert w.review.frame.currentText() == "Assembly"
    assert w.canvas.selected == "Q00" and w.canvas.mode == "mask"
    prefs.set_keys({})
    assert w.build_action.shortcut().toString() == "F5"
    assert w.close() and not errors, errors


if __name__ == "__main__":
    _exercise(sys.argv[1], Path(sys.argv[2]))
