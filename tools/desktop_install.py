"""Offline Windows installer. Run with the extracted kit's private interpreter."""

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from edaq.desktop._runtime_lock import RuntimeLock

MARKER = ".edaq-desktop.json"
KIT = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _child(root, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError(f"Invalid kit path / 无效安装路径 {name!r}")
    parts = name.split("/")
    if any(not p or p in (".", "..") or p[-1:] in (" ", ".") for p in parts):
        raise ValueError(name)
    if any(re.search(r'[<>:"|?*\x00-\x1f]', p) for p in parts):
        raise ValueError(name)
    if any(re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p) for p in parts):
        raise ValueError(name)
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError(name)
    return path


def _manifest(kit):
    raw = (kit / MARKER).read_bytes()
    data = json.loads(raw)
    files = data["files"]
    if not isinstance(files, dict) or not files:
        raise ValueError("Empty or invalid kit manifest / 安装清单无效")
    seen = set()
    for name, expected in files.items():
        _child(kit, name)
        if (
            name.casefold() in seen
            or not isinstance(expected, str)
            or not re.fullmatch("[0-9a-f]{64}", expected)
        ):
            raise ValueError(name)
        seen.add(name.casefold())
    return raw, files


def _remove(root, files):
    kept = []
    folders = set()
    # Validate every entry before deleting anything.
    paths = {name: _child(root, name) for name in files}
    for name, path in paths.items():
        if path.exists():
            if not path.is_file() or digest(path) != files[name]:
                kept.append(name)
                continue
            path.unlink()
        folder = path.parent
        while folder != root:
            folders.add(folder)
            folder = folder.parent
    for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    return kept


def _root(root):
    raw = Path(os.path.abspath(root))
    if raw.resolve() != raw or raw.parent == raw:
        raise ValueError("Choose a regular installation directory / 请选择普通安装目录")
    return raw


def install(kit, root, link=None):
    root = _root(root)
    kit = kit.resolve()
    raw, files = _manifest(kit)
    root.parent.mkdir(parents=True, exist_ok=True)
    with RuntimeLock(root / "runtime", exclusive=True):
        if root.exists() or root.is_symlink():
            raise FileExistsError(
                f"Choose an unused directory or uninstall the previous version / "
                f"请先卸载原版本，或使用新的目录 {root}"
            )
        if link and (link.exists() or link.is_symlink()):
            raise FileExistsError(link)
        # Windows rename publishes a complete, verified install in one filesystem operation.
        with TemporaryDirectory(prefix=".edaq-install-", dir=root.parent) as temp:
            stage = Path(temp) / "app"
            stage.mkdir()
            for name, expected in files.items():
                source = _child(kit, name)
                if not source.is_file():
                    raise ValueError(name)
                dest = _child(stage, name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
                if digest(dest) != expected:
                    raise ValueError(f"File verification failed / 安装文件校验失败 {name}")
            (stage / MARKER).write_bytes(raw)
            # Recheck before rename so existing directories are never accepted.
            if root.exists() or root.is_symlink():
                raise FileExistsError(root)
            stage.rename(root)
        try:
            if link:
                link.parent.mkdir(parents=True, exist_ok=True)
                with link.open("xb") as stream:
                    stream.write(_shortcut())
        except OSError:
            # Only our complete, just-published installation is eligible for rollback.
            _remove(root, files)
            (root / MARKER).unlink()
            if not any(root.iterdir()):
                root.rmdir()
            raise
    print(f"Installed EDA-Q Desktop in {root}")


def _shortcut():
    return b'@echo off\r\ncall "%LOCALAPPDATA%\\Programs\\EDA-Q Desktop\\EDA-Q.cmd" %*\r\n'


def _preflight(root, files):
    """Check deletion access before changing an installation, including older runtimes."""
    if os.name != "nt":
        return
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    for name in files:
        path = _child(root, name)
        if not path.exists() or not path.is_file() or digest(path) != files[name]:
            continue
        handle = create(str(path), 0x10000, 7, None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise OSError(
                ctypes.get_last_error(),
                "Close running applications or check permissions / 请关闭程序并检查权限",
                str(path),
            )
        close(handle)


def uninstall(kit, root, link=None):
    root = _root(root)
    raw, files = _manifest(kit.resolve())
    marker = _child(root, MARKER)
    if not marker.is_file() or marker.read_bytes() != raw:
        raise ValueError("Use this version's original kit / 请使用本版本原安装包卸载")
    with RuntimeLock(root / "runtime", exclusive=True):
        _preflight(root, files)
        kept = _remove(root, files)
        if link and link.is_file() and link.read_bytes() == _shortcut():
            link.unlink()
        marker.unlink()
        if not any(root.iterdir()):
            root.rmdir()
        else:
            print(f"Kept additional files and {len(kept)} modified files in {root}")
    print("Uninstalled EDA-Q Desktop. Workspace data was left intact.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("--target", type=Path, help="Use a custom directory without a menu entry")
    args = parser.parse_args()
    root = args.target or Path(os.environ["LOCALAPPDATA"]) / "Programs/EDA-Q Desktop"
    link = None
    if args.target is None:
        link = (
            Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/EDA-Q Desktop.cmd"
        )
    fn = install if args.action == "install" else uninstall
    try:
        fn(KIT, root, link)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"EDA-Q {args.action} failed / 操作未完成\n{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
