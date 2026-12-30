"""Distribution checks also work without Git metadata."""

from zipfile import ZipFile

import pytest

from edaq._paths import state_dir, tutorial_dir
from edaq.agent._experience import journal_path
from tools.check_clean import export_zip, inspect_tree


def test_export_is_explicit_and_external(tmp_path):
    root = tmp_path / "checkout"
    (root / "tools").mkdir(parents=True)
    (root / "tools/release_files.txt").write_text("README.md\n")
    (root / "README.md").write_text("read me")
    for name in [".venv", ".git", ".cache"]:
        (root / name).mkdir()
        (root / name / "local.txt").write_text("private")
    files, errors = inspect_tree(root)
    assert not errors
    assert inspect_tree(root, strict=True)[1] == ["Local cache: .cache"]
    target = tmp_path / "source.zip"
    export_zip(root, files, target)
    with ZipFile(target) as archive:
        assert sorted(archive.namelist()) == [
            "EDA-Qv4/README.md",
            "EDA-Qv4/tools/release_files.txt",
        ]
    with pytest.raises(FileExistsError):
        export_zip(root, files, target)
    with pytest.raises(ValueError):
        export_zip(root, files, root / "source.zip")
    (root / "tools/private.py").touch()
    (root / "README.md").write_text("C:" + "/Users/" + "local/file")
    assert len(inspect_tree(root)[1]) == 2


def test_source_checkout_state_is_external(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "edaq/agent").mkdir(parents=True)
    (root / "edaq/agent/_experience.py").touch()
    (root / "pyproject.toml").touch()
    monkeypatch.setenv("EDAQ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("EDAQ_TUTORIAL_OUTPUT", raising=False)
    assert state_dir(root) != state_dir(tmp_path / "other")
    assert journal_path(root).is_relative_to(state_dir(root))
    assert tutorial_dir(root).is_relative_to(state_dir(root))
    monkeypatch.setenv("EDAQ_TUTORIAL_OUTPUT", str(root / "tutorials"))
    with pytest.raises(ValueError):
        tutorial_dir(root)


def test_listed_documentation_images_only(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "docs/images").mkdir(parents=True)
    asset = "docs/images/demo.png"
    (tmp_path / "tools/release_files.txt").write_text(asset + "\n")
    (tmp_path / asset).write_bytes(b"\x89PNG\r\n\x1a\n")
    assert not inspect_tree(tmp_path)[1]
    (tmp_path / asset).write_text("wrong format")
    assert inspect_tree(tmp_path)[1] == [f"Invalid documentation image: {asset}"]
    (tmp_path / "docs/images/private.png").touch()
    assert len(inspect_tree(tmp_path)[1]) == 2
