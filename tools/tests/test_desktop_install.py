"""Verify kit boundaries without requiring a local Qt installation."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_install import MARKER, digest, install, uninstall  # noqa: E402


@pytest.mark.skipif(sys.version_info < (3, 11), reason="The kit bundles Python 3.12")
def test_install_ownership(tmp_path):
    kit = tmp_path / "kit"
    kit.mkdir()
    app = tmp_path / "installed"
    link = tmp_path / "start.cmd"
    for name in ("alpha", "beta"):
        (kit / name).write_bytes(b"original")
    data = {"files": {p.name: digest(p) for p in kit.iterdir()}}
    marker = kit / MARKER
    marker.write_text(json.dumps(data), encoding="utf8")
    install(kit, app, link)
    assert link.is_file()
    with pytest.raises(FileExistsError):
        install(kit, app, link)
    (app / "alpha").write_bytes(b"modified")
    (app / "my-project").write_bytes(b"design")
    uninstall(kit, app, link)
    assert not link.exists() and not (app / "beta").exists()
    assert (app / "alpha").read_bytes() == b"modified"
    assert (app / "my-project").read_bytes() == b"design"
    with pytest.raises(ValueError):
        uninstall(kit, app, link)
    marker.write_text(json.dumps({"files": {"../outside": "bad"}}), encoding="utf8")
    with pytest.raises(ValueError):
        install(kit, tmp_path / "other")
