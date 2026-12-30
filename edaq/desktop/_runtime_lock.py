"""Shared application leases and exclusive maintenance leases, outside the checkout."""

import hashlib
import os
import sys
import tempfile
from pathlib import Path


class RuntimeLock:
    """Use OS file locks so a terminated process releases its lease automatically."""

    def __init__(self, runtime, *, exclusive=False):
        name = os.path.normcase(str(Path(runtime).resolve()))
        key = hashlib.sha256(os.fsencode(name)).hexdigest()
        folder = Path(tempfile.gettempdir()) / "edaq-runtime-locks"
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / (key + ".lock")
        self.exclusive = exclusive
        self.stream = None

    def acquire(self):
        if self.stream is not None:
            return self
        stream = self.path.open("a+b")
        if not self.path.stat().st_size:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if sys.platform == "win32":
                import ctypes
                import msvcrt
                from ctypes import wintypes

                class Overlapped(ctypes.Structure):
                    _fields_ = [
                        ("Internal", ctypes.c_size_t),
                        ("InternalHigh", ctypes.c_size_t),
                        ("Offset", wintypes.DWORD),
                        ("OffsetHigh", wintypes.DWORD),
                        ("hEvent", wintypes.HANDLE),
                    ]

                lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
                lock.argtypes = [
                    wintypes.HANDLE,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.POINTER(Overlapped),
                ]
                lock.restype = wintypes.BOOL
                # LockFileEx distinguishes shared readers from exclusive maintenance.
                # Closing the handle releases the lock, including after a crash.
                if not lock(
                    msvcrt.get_osfhandle(stream.fileno()),
                    1 | (2 if self.exclusive else 0),
                    0,
                    1,
                    0,
                    ctypes.byref(Overlapped()),
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
            else:
                import fcntl

                mode = fcntl.LOCK_EX if self.exclusive else fcntl.LOCK_SH
                fcntl.flock(stream.fileno(), mode | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise RuntimeError(
                "EDA-Q is running or maintenance is in progress. "
                "Close all instances and retry. / 请关闭 EDA-Q 所有实例后重试。"
            ) from None
        self.stream = stream
        return self

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()
