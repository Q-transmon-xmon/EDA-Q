"""A single cancellable job per editor. Ignore stale completions even after undo."""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal


def studies_dir():
    from edaq._paths import state_dir

    return state_dir(Path(__file__).resolve().parents[2]) / "studies"


class Job(QObject):
    done = Signal(object)

    def __init__(
        self,
        doc,
        pdk_path="",
        output=None,
        parent=None,
        pdk_revision=None,
        review=None,
        study=None,
        structure=False,
        structure_delivery=None,
    ):
        super().__init__(parent)
        self.doc = doc
        self.revision = doc.revision
        self.export = bool(output)
        self.review = review
        self.study = study
        self.structure = structure
        self.open_study: str | None = None
        self.cancelled = False
        self.finished = False
        self.tmp = TemporaryDirectory(dir=output or None, prefix=".edaq-desktop-")
        self.path = Path(self.tmp.name)
        folder = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6]
        self.destination = Path(output) / folder if output else None
        self.study_folder = None
        if study is not None:
            self.study_folder = studies_dir() / folder
        payload = {
            "study": study,
            "structure": structure,
            "structure_delivery": structure_delivery,
            "study_folder": str(self.study_folder) if self.study_folder else None,
            "project": doc.project.document,
            "review": review,
            "profile": doc.profile,
            "pdk_path": str(pdk_path),
            "output": str(self.path / "masks") if output else None,
        }
        if (self.export or review is not None or structure) and pdk_revision:
            payload["project"]["profiles"][doc.profile]["pdk_revision"] = pdk_revision
        (self.path / "request.json").write_text(
            json.dumps(payload, allow_nan=False), encoding="utf8"
        )
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.log = bytearray()
        self.process.readyReadStandardOutput.connect(self._drain)
        self.process.finished.connect(self._finish)
        self.process.errorOccurred.connect(self._error)
        env = QProcessEnvironment.systemEnvironment()
        from . import _i18n

        env.insert("EDAQ_WORKER_LANGUAGE", _i18n.language)
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONDONTWRITEBYTECODE", "1")
        self.process.setProcessEnvironment(env)
        # Support both an installed wheel and an unpacked source checkout.
        self.process.setWorkingDirectory(str(Path(__file__).resolve().parents[2]))

    def start(self):
        exe = Path(sys.executable)
        if os.name == "nt" and exe.name.lower() == "pythonw.exe":
            exe = exe.with_name("python.exe")
        self.process.start(str(exe), ["-B", "-m", "edaq.desktop._worker", str(self.path)])

    def cancel(self):
        if self.finished:
            return
        self.cancelled = True
        # Let native processes close their own files before cleanup.
        if (self.path / "running-deck").exists() or (self.path / "running-solver").exists():
            (self.path / "cancel").touch()
        else:
            self.process.kill()

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._finish(-1)

    def _drain(self):
        self.log.extend(self.process.readAllStandardOutput().data())
        del self.log[:-8192]

    def _finish(self, code, *args):
        if self.finished:
            return
        self.finished = True
        self._drain()
        result: dict
        try:
            if self.cancelled:
                result = {"cancelled": True}
            elif code:
                result = {
                    "error": self.log.decode("utf8", errors="replace") or self.process.errorString()
                }
            else:
                result = json.loads((self.path / "result.json").read_text(encoding="utf8"))
                if "structure" in result:
                    import numpy as np

                    with np.load(self.path / "structure.npz", allow_pickle=False) as arrays:
                        for i, row in enumerate(result["structure"]["layers"]):
                            row["vertices"] = arrays[f"points_{i}"]
                            row["faces"] = arrays[f"faces_{i}"]
                if "review" in result:
                    from ._mask_paths import load_paths

                    result["display_paths"] = load_paths(self.path / "display.bin")
                    result["archive"] = (self.path / "evidence.zip").read_bytes()
                if self.destination and result.get("verified"):
                    if self.destination.exists():
                        raise FileExistsError(self.destination)
                    (self.path / "masks").rename(self.destination)
                    result = {"output": str(self.destination)}
        except (OSError, ValueError) as exc:
            result = {"error": str(exc)}
        finally:
            try:
                self.tmp.cleanup()
            except OSError as exc:
                result["cleanup_error"] = str(exc)
        self.done.emit(result)
        self.deleteLater()
