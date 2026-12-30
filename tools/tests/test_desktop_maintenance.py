"""Exercise failure rollback and runtime leases without requiring Qt."""

import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import desktop_install as setup  # noqa: E402

from edaq.desktop._journal import Journal, log_dir  # noqa: E402
from edaq.desktop._runtime_lock import RuntimeLock  # noqa: E402


@pytest.fixture
def kit(tmp_path):
    source = tmp_path / "kit"
    source.mkdir()
    for name in ("alpha", "sub/beta"):
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"program")
    files = {
        str(p.relative_to(source).as_posix()): setup.digest(p)
        for p in source.rglob("*")
        if p.is_file()
    }
    (source / setup.MARKER).write_text(json.dumps({"files": files}), encoding="utf8")
    return source


@pytest.mark.parametrize("failure", ["hash", "copy", "link"])
def test_no_partial_install(kit, tmp_path, failure):
    target = tmp_path / "app"
    link = tmp_path / "menu" / "app.cmd"
    if failure == "hash":
        (kit / "alpha").write_bytes(b"broken")
        with pytest.raises(ValueError):
            setup.install(kit, target, link)
    elif failure == "copy":
        original = setup.shutil.copyfile

        def fail(source, dest):
            Path(dest).write_bytes(b"partial")
            raise OSError("disk full")

        with patch.object(setup.shutil, "copyfile", side_effect=fail):
            with pytest.raises(OSError):
                setup.install(kit, target, link)
        assert setup.shutil.copyfile is original
    else:
        link.parent.write_bytes(b"file blocks menu directory")
        with pytest.raises(OSError):
            setup.install(kit, target, link)
        link.parent.unlink()
    assert not target.exists() and not link.exists()
    assert not list(tmp_path.glob(".edaq-install-*"))
    (kit / "alpha").write_bytes(b"program")
    setup.install(kit, target, link)
    setup.uninstall(kit, target, link)
    assert not target.exists()


@pytest.mark.parametrize(
    "name",
    [
        "../outside",
        "/absolute",
        "x/../z",
        "x//y",
        "x./a",
        "aux",
        "sub/COM1.txt",
        "sub/a:b",
        "alpha\\z",
    ],
)
def test_paths_rejected_before_mutation(kit, tmp_path, name):
    metadata = json.loads((kit / setup.MARKER).read_bytes())
    metadata["files"][name] = "0" * 64
    (kit / setup.MARKER).write_text(json.dumps(metadata), encoding="utf8")
    target = tmp_path / "app"
    with pytest.raises(ValueError):
        setup.install(kit, target)
    assert not target.exists()


def test_all_paths_checked_before_uninstall(kit, tmp_path):
    target = tmp_path / "app"
    setup.install(kit, target)
    real_child = setup._child

    def reject_late_path(root, name):
        if name == "sub/beta":
            raise ValueError(name)
        return real_child(root, name)

    with (
        patch.object(setup, "_preflight"),
        patch.object(setup, "_child", side_effect=reject_late_path),
    ):
        with pytest.raises(ValueError):
            setup.uninstall(kit, target)
    assert (target / "alpha").read_bytes() == b"program"
    assert (target / "sub/beta").read_bytes() == b"program"


def test_running_application_prevents_mutation(kit, tmp_path):
    target = tmp_path / "app"
    setup.install(kit, target)
    lease = RuntimeLock(target / "runtime").acquire()
    try:
        with pytest.raises(RuntimeError):
            setup.uninstall(kit, target)
        assert (target / "alpha").is_file() and (target / setup.MARKER).is_file()
    finally:
        lease.close()
    setup.uninstall(kit, target)
    assert not target.exists()


@pytest.mark.parametrize(
    "exclusive,second", [(False, False), (False, True), (True, False), (True, True)]
)
def test_lease_processes(tmp_path, exclusive, second):
    runtime = tmp_path / "runtime"
    child = (
        "from edaq.desktop._runtime_lock import RuntimeLock; RuntimeLock(__import__('sys').argv[1],exclusive="
        + str(second)
        + ").acquire()"
    )
    with RuntimeLock(runtime, exclusive=exclusive):
        run = subprocess.run(
            [sys.executable, "-B", "-c", child, str(runtime)],
            capture_output=True,
            text=True,
            check=False,
        )
    assert (run.returncode == 0) == (not exclusive and not second), run.stderr
    with RuntimeLock(runtime, exclusive=True):
        pass


def test_abandoned_process_releases_runtime_lease(tmp_path):
    runtime = tmp_path / "runtime"
    ready = tmp_path / "ready"
    child = (
        "from pathlib import Path; import os,sys; "
        "from edaq.desktop._runtime_lock import RuntimeLock; "
        "lease=RuntimeLock(sys.argv[1]).acquire(); "
        "Path(sys.argv[2]).write_text('ready'); os._exit(0)"
    )
    subprocess.run(
        [sys.executable, "-B", "-c", child, str(runtime), str(ready)],
        check=True,
        timeout=10,
    )
    assert ready.read_text() == "ready"
    with RuntimeLock(runtime, exclusive=True):
        pass


def test_journal_records_thread_and_startup_failures(tmp_path, monkeypatch):
    monkeypatch.setenv("EDAQ_STATE_DIR", str(tmp_path / "state"))
    old_hook = sys.excepthook
    old_thread_hook = threading.excepthook
    with Journal() as journal:
        journal.startup_failure(RuntimeError("startup sentinel"))

        def fail():
            raise LookupError("thread sentinel")

        thread = threading.Thread(target=fail)
        thread.start()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert list(journal.pending) == ["RuntimeError", "LookupError"]
        journal.handler.flush()
        output = journal.path.read_text(encoding="utf8")
        assert "startup sentinel" in output and "thread sentinel" in output
    assert sys.excepthook is old_hook
    assert threading.excepthook is old_thread_hook


def test_journal_keeps_only_recent_python_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("EDAQ_STATE_DIR", str(tmp_path / "state"))
    folder = log_dir()
    folder.mkdir(parents=True)
    for pid in range(100, 112):
        (folder / f"desktop-{pid}.log").write_text("old")
        (folder / f"desktop-{pid}.fault.log").write_text("old native record")
    # Native fault records do not count as independent application sessions.
    (folder / "desktop-999.fault.log").write_text("recent native record")
    with Journal() as journal:
        retained = [
            p for p in folder.glob("desktop-*.log") if re.fullmatch(r"desktop-\d+\.log", p.name)
        ]
        assert journal.path in retained
        assert len(retained) == 10
        assert (folder / "desktop-999.fault.log").exists()
        assert len(list(folder.glob("desktop-*.fault.log"))) <= 10
