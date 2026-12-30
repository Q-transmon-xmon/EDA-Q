"""Keep local state separate for each source checkout."""

import hashlib
import os
from pathlib import Path


def _external(path: Path, root: Path) -> Path:
    path = path.expanduser().resolve()
    if path == root or root in path.parents:
        raise ValueError(f"Choose an output directory outside the source tree: {path}")
    return path


def state_dir(root: Path) -> Path:
    root = root.resolve()
    key = hashlib.sha256(os.fsencode(os.path.normcase(root))).hexdigest()[:12]
    base = Path(os.environ.get("EDAQ_STATE_DIR", Path.home() / ".edaq/workspaces"))
    return _external(base / key, root)


def tutorial_dir(root: Path) -> Path:
    base = Path(os.environ.get("EDAQ_TUTORIAL_OUTPUT", state_dir(root) / "tutorials"))
    return _external(base, root.resolve())
