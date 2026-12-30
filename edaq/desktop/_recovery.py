"""Atomic snapshots of editable inputs. A live editor owns its recovery lock."""

import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QIODevice, QLockFile, QSaveFile
from PySide6.QtWidgets import QInputDialog, QMessageBox

from edaq._paths import state_dir
from edaq.layout.project import LayoutProject

from ._document import Document
from ._i18n import tr


def desktop_dir():
    return state_dir(Path(__file__).resolve().parents[2]) / "desktop"


def _lock(path):
    lock = QLockFile(str(path.with_suffix(".lock")))
    # An idle editor may have a snapshot open for days. Check owner liveness only.
    lock.setStaleLockTime(0)
    return lock


class Recovery:
    def __init__(self):
        self.path = desktop_dir() / "recovery" / (uuid4().hex + ".json")
        self.lock = _lock(self.path)
        self.latest = None
        self.error = ""

    def clear(self):
        if self.lock.isLocked():
            self.path.unlink(missing_ok=True)
            self.lock.unlock()
        self.latest = None

    def sync(self, doc):
        try:
            if not doc.dirty:
                self.clear()
            elif self.latest != (doc, doc.revision):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if not self.lock.isLocked() and not self.lock.tryLock(0):
                    raise OSError(self.path)
                raw = json.dumps(
                    {
                        "project": doc.project.document,
                        "profile": doc.profile,
                        "source": str(doc.path or ""),
                    },
                    allow_nan=False,
                    ensure_ascii=False,
                ).encode()
                f = QSaveFile(str(self.path))
                if (
                    not f.open(QIODevice.OpenModeFlag.WriteOnly)
                    or f.write(raw) != len(raw)
                    or not f.commit()
                ):
                    raise OSError(f.errorString())
                self.latest = (doc, doc.revision)
            self.error = ""
        except (OSError, TypeError, ValueError) as exc:
            self.error = str(exc)
        return not self.error

    def candidates(self):
        result = {}
        for path in self.path.parent.glob("*.json"):
            if path == self.path or path.is_symlink():
                continue
            lock = _lock(path)
            if not lock.tryLock(0):
                continue
            try:
                stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                name = json.loads(path.read_text(encoding="utf8"))["project"]["name"]
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                stamp, name = "", tr("无法读取的快照")
            finally:
                lock.unlock()
            result[f"{stamp}    {name}    ·    {path.stem[:8]}"] = path
        return dict(sorted(result.items(), reverse=True))

    def restore(self, path, editor):
        lock = _lock(path)
        if not lock.tryLock(0):
            raise OSError(tr("此快照正在使用中"))
        try:
            payload = json.loads(path.read_text(encoding="utf8"))
            doc = Document(LayoutProject(payload["project"]), payload["profile"])
            doc.saved = None
            editor.replace_document(doc)
            # Keep the previous copy if the user cancelled or the new snapshot failed.
            if editor.doc is doc and self.sync(doc):
                path.unlink(missing_ok=True)
                editor.ui.message(tr("已恢复到未命名副本，请另存工程。"))
        finally:
            lock.unlock()

    def prompt(self, editor, startup=False):
        options = self.candidates()
        title = tr("恢复未保存的工程…")
        if not options:
            if not startup:
                QMessageBox.information(editor.ui, title, tr("没有可恢复的工程。"))
            return
        name, ok = QInputDialog.getItem(
            editor.ui, title, tr("选择快照并以副本打开。取消可保留快照。"), list(options), 0, False
        )
        if ok and name in options:
            try:
                self.restore(options[name], editor)
            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
                OverflowError,
                OSError,
                RuntimeError,
            ) as exc:
                editor.warn(tr("无法恢复工程，原快照已保留。\n{}", exc))
