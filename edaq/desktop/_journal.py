"""Bounded local crash records. No automatic uploads or project document dumps."""

import faulthandler
import logging
import os
import re
import sys
import threading
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

from edaq._paths import state_dir

from ._runtime_lock import RuntimeLock


def log_dir():
    return state_dir(Path(__file__).resolve().parents[2]) / "desktop" / "logs"


class Journal:
    def __init__(self):
        self.folder = log_dir()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / f"desktop-{os.getpid()}.log"
        self.lease = RuntimeLock(self.path).acquire()
        self.logger = logging.Logger("edaq.desktop.errors")
        self.handler = RotatingFileHandler(
            self.path, maxBytes=262144, backupCount=2, encoding="utf8"
        )
        self.handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        self.logger.addHandler(self.handler)
        self.pending: deque[str] = deque(maxlen=100)
        self.native = None
        self.timer = None
        self.previous = sys.excepthook
        self.thread_previous = threading.excepthook
        self.handling = threading.local()
        self._prune()

    def _prune(self):
        old = sorted(
            (
                p
                for p in self.folder.glob("desktop-*.log")
                if p != self.path and re.fullmatch(r"desktop-\d+\.log", p.name)
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for path in old[9:]:
            try:
                with RuntimeLock(path, exclusive=True):
                    for file in (
                        path,
                        path.with_name(path.name + ".1"),
                        path.with_name(path.name + ".2"),
                        path.with_suffix(".fault.log"),
                        path.with_suffix(".fault.previous.log"),
                    ):
                        file.unlink(missing_ok=True)
            except (OSError, RuntimeError):
                continue

    def record(self, typ, value, tb, *, thread=False):
        if getattr(self.handling, "active", False):
            self.previous(typ, value, tb)
            return
        self.handling.active = True
        try:
            self.logger.error("Unhandled Python exception", exc_info=(typ, value, tb))
            self.pending.append(type(value).__name__)
        finally:
            self.handling.active = False

    def _thread(self, args):
        self.record(args.exc_type, args.exc_value, args.exc_traceback, thread=True)

    def __enter__(self):
        sys.excepthook = self.record
        threading.excepthook = self._thread
        if not faulthandler.is_enabled():
            native_path = self.path.with_suffix(".fault.log")
            if native_path.exists() and native_path.stat().st_size > 262144:
                native_path.replace(native_path.with_suffix(".previous.log"))
            self.native = native_path.open("a", encoding="utf8")
            faulthandler.enable(file=self.native, all_threads=True)
        return self

    def attach(self, window):
        from PySide6.QtCore import QTimer

        self.timer = QTimer(window)
        self.timer.setInterval(400)
        self.timer.timeout.connect(lambda: self.notify(window))
        self.timer.start()

    def notify(self, window):
        if not self.pending:
            return
        self.pending.clear()
        from PySide6.QtWidgets import QMessageBox

        from ._i18n import tr

        QMessageBox.warning(
            window,
            tr("运行错误"),
            tr(
                "发生未处理错误。可能已保留工程快照，请确认工程已保存并检查本地日志。\n{}",
                str(self.path),
            ),
        )

    def startup_failure(self, exc):
        self.record(type(exc), exc, exc.__traceback__)
        text = (
            "EDA-Q could not start. 本次启动未完成。\n"
            f"{type(exc).__name__}\n{exc}\n日志 / Log\n{self.path}"
        )
        if isinstance(exc, ModuleNotFoundError) and (exc.name or "").startswith("PySide6"):
            text += (
                '\n源码环境请执行 / For source installs run\npython -m pip install -e ".[desktop]"'
            )
        if os.name == "nt" and sys.stderr is None:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "EDA-Q", 0x10)
        elif sys.stderr is not None:
            print(text, file=sys.stderr)

    def __exit__(self, *_):
        if self.timer:
            self.timer.stop()
        sys.excepthook = self.previous
        threading.excepthook = self.thread_previous
        if self.native:
            faulthandler.disable()
            self.native.close()
        self.handler.close()
        self.lease.close()
