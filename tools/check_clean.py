"""Check the source distribution, optionally writing a clean ZIP outside the checkout."""

import argparse
import json
import re
import stat
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = "tools/release_files.txt"
CACHES = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".ipynb_checkpoints",
    ".cache",
    "build",
    "dist",
    "edaq.egg-info",
}
LOCAL_PATH = re.compile(
    r"(?i)(?:\b[a-z]:[/\\]+(?:users|eda-q-new|scpd|work[/\\]+pycharmprojects)[/\\ (]|"
    r"/(?:Users|home)/[^/\s]+/)"
)


def inspect_tree(root, *, strict=False):
    """Only source modules and reviewed assets can enter an archive."""
    errors = []
    files = []
    manifest = root / DATA
    allowed = set(manifest.read_text(encoding="utf-8").splitlines()) | {DATA}

    def visit(folder):
        for path in folder.iterdir():
            rel = path.relative_to(root)
            name = rel.as_posix()
            if name in {".git", ".venv"}:
                continue
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                errors.append(f"Linked path: {name}")
                continue
            if path.is_dir():
                if path.name in CACHES:
                    if strict:
                        errors.append(f"Local cache: {name}")
                else:
                    visit(path)
                continue
            if not stat.S_ISREG(info.st_mode) or name not in allowed:
                errors.append(f"Unexpected file: {name}")
                continue
            files.append(name)
            if rel.parent.as_posix() == "docs/images" and path.suffix in (".png", ".gif"):
                with path.open("rb") as stream:
                    header = stream.read(8)
                valid = (
                    header == b"\x89PNG\r\n\x1a\n"
                    if path.suffix == ".png"
                    else header.startswith((b"GIF87a", b"GIF89a"))
                )
                if not valid:
                    errors.append(f"Invalid documentation image: {name}")
                continue
            if path.suffix not in {".pdf", ".pptx", ".zip", ".pt", ".npz"}:
                try:
                    text = path.read_text(encoding="utf-8")
                    if LOCAL_PATH.search(text):
                        errors.append(f"Local machine path: {name}")
                    if path.suffix == ".ipynb":
                        nb = json.loads(text)
                        meta = nb.get("metadata", {})
                        if (
                            "last_execution" in meta.get("edaq", {})
                            or "widgets" in meta
                            or any(
                                cell.get("outputs")
                                or cell.get("execution_count") is not None
                                or "execution" in cell.get("metadata", {})
                                for cell in nb["cells"]
                            )
                        ):
                            errors.append(f"Notebook contains execution data: {name}")
                except (ValueError, KeyError, TypeError) as exc:
                    errors.append(f"Unreadable source: {name} ({exc})")

    visit(root)
    errors.extend(f"Missing release file: {name}" for name in sorted(allowed.difference(files)))
    return sorted(files), errors


def export_zip(root, files, target):
    target = target.resolve()
    if target.is_relative_to(root.resolve()) or target.suffix.lower() != ".zip":
        raise ValueError("Choose a new .zip outside the checkout")
    with zipfile.ZipFile(target, "x") as archive:
        for name in files:
            entry = zipfile.ZipInfo(f"EDA-Qv4/{name}")
            archive.writestr(entry, (root / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="Also report development caches")
    parser.add_argument("--export", type=Path, help="New ZIP file outside the source tree")
    args = parser.parse_args()
    files, errors = inspect_tree(ROOT, strict=args.strict)
    if errors:
        for error in errors:
            print(error)
        return 1
    if args.export:
        try:
            export_zip(ROOT, files, args.export)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    print(f"Source distribution checked: {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
