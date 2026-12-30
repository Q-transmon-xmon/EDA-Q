"""Exercise a trusted, locally built kit without the checkout or developer interpreter."""

import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory


def _exercise(work, kit):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    import edaq
    from edaq.desktop._document import Document, make_project
    from edaq.desktop._window import create

    runtime = Path(sys.executable).parent.resolve()
    assert Path(edaq.__file__).resolve().is_relative_to(runtime)
    assert all(Path(entry).resolve().is_relative_to(runtime) for entry in sys.path), sys.path
    print(f"Runtime {sys.version.split()[0]}, Qt imported. Module: {edaq.__file__}", flush=True)
    app, w = create()
    installer = kit / "installer.py"
    blocked = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(installer), "uninstall"],
        cwd=work,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert blocked.returncode == 1 and runtime.joinpath("python.exe").is_file(), (
        blocked.returncode,
        blocked.stdout,
        blocked.stderr,
    )
    assert "running" in blocked.stderr.lower() or "运行" in blocked.stderr
    print("Uninstall correctly refused while the desktop runtime is leased.", flush=True)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    ed = w.editor
    errors = []
    ed.warn = errors.append
    QMessageBox.warning = lambda *a: errors.append(a[-1])

    def wait():
        deadline = time.monotonic() + 100
        while ed.job and time.monotonic() < deadline:
            QTest.qWait(40)
        assert not ed.job and not errors, errors

    doc = Document(make_project("Grid_04", 2, 2))
    doc.saved = None
    ed.replace_document(doc)
    expected = doc.project.document
    path = work / "测试工程.json"
    QFileDialog.getSaveFileName = lambda *args: (str(path), "")
    assert ed.save()
    w.open_path(path)
    assert ed.doc is not doc and ed.doc.project.document == expected
    w.preferences.change("language", "en")
    w.preferences.change("theme", "light")
    assert "Build" in w.build_button.text()
    w.build_action.trigger()
    wait()
    assert w.canvas.mode == "layout"
    ed.start_job(work)
    wait()
    folder = Path(ed.last_output)
    report = json.loads((folder / "project-report.json").read_text(encoding="utf8"))
    assert report["connectivity_passed"] and not report["fabrication_released"]
    assert len(list(folder.glob("*.gds"))) == len(list(folder.glob("*.oas"))) == 2
    w.review_actions[0].trigger()
    wait()
    assert w.review.scene.report["mask_match"]
    w.select("Q00")
    from edaq.desktop._study_view import StudyWindow

    ed.study = StudyWindow(w, "Q00")
    ed.study.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    ed.research()
    ed.study.tune.click()
    wait()
    assert ed.study.trials_table.rowCount() > 1
    print(
        "Save, reopen, layout, GDS/OASIS export, connectivity, mask comparison and tuning passed.",
        flush=True,
    )
    assert w.close()


def verify(archive):
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("Use Windows Python without -O.")
    with TemporaryDirectory(prefix="edaq-verify-") as tmp:
        work = Path(tmp)
        with zipfile.ZipFile(archive) as source:
            source.extractall(work)
        kit = work / "EDA-Q"
        appdata = work / "profile"
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(
                ("PYTHON", "VIRTUAL_ENV", "QT_", "EDAQ_", "CONDA", "QML", "MPL", "PROJ_", "GDAL_")
            )
        }
        env.update(
            LOCALAPPDATA=str(appdata),
            APPDATA=str(appdata),
            USERPROFILE=str(appdata),
            EDAQ_STATE_DIR=str(work / "state"),
            EDAQ_AGENT_WORKSPACE=str(work / "agent"),
            QT_QPA_PLATFORM="windows",
            PATH=os.environ["SystemRoot"] + "\\System32",
        )

        def run(*args):
            subprocess.run(
                args, cwd=work, env=env, check=True, timeout=480, stdin=subprocess.DEVNULL
            )

        runtime = appdata / "Programs/EDA-Q Desktop/runtime"
        link = appdata / "Microsoft/Windows/Start Menu/Programs/EDA-Q Desktop.cmd"
        run(kit / "Install.cmd")
        assert link.is_file()
        print("Offline install succeeded.", flush=True)
        run(
            runtime / "python.exe",
            "-I",
            "-B",
            "-X",
            "utf8",
            Path(__file__).resolve(),
            "--exercise",
            work,
            kit,
        )
        run(kit / "Uninstall.cmd")
        assert not link.exists() and not runtime.parent.exists()
        assert (work / "测试工程.json").is_file()
        print("Uninstall passed. User project retained.")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--exercise":
        _exercise(Path(sys.argv[2]), Path(sys.argv[3]))
    elif len(sys.argv) == 2:
        verify(Path(sys.argv[1]).resolve())
    else:
        raise SystemExit("Usage: python -B tools/verify_desktop_kit.py PATH_TO_TRUSTED_ZIP")
