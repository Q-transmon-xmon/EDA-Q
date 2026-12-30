"""Build a Windows x64 test kit outside the source checkout with Python 3.12 and uv."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import zipfile
from importlib.metadata import distributions
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_install import MARKER, digest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"


def _copy_runtime(runtime):
    base = Path(sys.base_prefix)
    runtime.mkdir()
    for name in (
        "python.exe",
        "pythonw.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "LICENSE.txt",
    ):
        shutil.copyfile(base / name, runtime / name)
    for name in ("Lib", "DLLs"):
        shutil.copytree(
            base / name,
            runtime / name,
            ignore=shutil.ignore_patterns(
                "site-packages",
                "__pycache__",
                "*.pyc",
                "*.pyo",
                "test",
                "tests",
                "idlelib",
                "ensurepip",
                "tkinter",
                "turtledemo",
                "*.pdb",
                "*.pyd.lib",
                "_tkinter.pyd",
                "tk86t.dll",
                "tcl86t.dll",
            ),
        )
    (runtime / "python312._pth").write_text(".\nLib\nDLLs\nLib/site-packages\n", encoding="ascii")


def _dependencies(work, site, offline):
    source = work / "source"
    for name in (TOOLS / "release_files.txt").read_text(encoding="utf8").splitlines():
        if not (
            name.startswith("edaq/")
            or name
            in (
                "pyproject.toml",
                "README.md",
                "LICENSE",
                "COPYRIGHT.md",
                "LICENSE-APACHE-2.0",
                "examples/q36_tunable/LICENSE.scpd",
            )
        ):
            continue
        dest = source / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dest)

    def uv(*args):
        subprocess.run(["uv", *args, *(["--offline"] if offline else [])], cwd=work, check=True)

    uv("build", "--wheel", "--python", sys.executable, "--out-dir", str(work), str(source))
    (wheel,) = work.glob("edaq-*.whl")
    uv(
        "pip",
        "install",
        "--python",
        sys.executable,
        "--target",
        str(site),
        "--link-mode",
        "copy",
        "--only-binary",
        ":all:",
        "--no-compile-bytecode",
        "-r",
        str(TOOLS / "desktop_windows.txt"),
        "edaq[desktop] @ " + wheel.as_uri(),
    )
    # Some upstream wheels ship bytecode from the maintainer's build interpreter.
    for path in site.rglob("*.pyc"):
        path.unlink()
    # Script shims and wheel origin metadata contain absolute build-machine paths.
    for name in ("direct_url.json", "uv_cache.json"):
        for path in site.glob("edaq-*.dist-info/" + name):
            path.unlink()
    for folder in ("bin", "Scripts"):
        path = site / folder
        if path.is_dir() and path.resolve().parent == site.resolve():
            for shim in path.iterdir():
                if shim.is_file():
                    shim.unlink()
            path.rmdir()


def _licenses(kit, site, lgpl):
    licenses = kit / "licenses"
    licenses.mkdir()
    packages = []
    for dist in distributions(path=[str(site)]):
        meta = dist.metadata
        name = meta["Name"]
        license_id = meta.get("License-Expression") or meta.get("License") or ""
        packages.append(
            {
                "name": name,
                "version": dist.version,
                "license": license_id,
                "license_files": meta.get_all("License-File", []),
                "project": meta.get_all("Project-URL", []),
            }
        )
    (licenses / "packages.json").write_text(
        json.dumps(sorted(packages, key=lambda v: v["name"].lower()), indent=2, ensure_ascii=False),
        encoding="utf8",
    )
    gpl = next(site.glob("klayout-*.dist-info/LICENSE"))
    for src, name, heading in (
        (lgpl, "LGPL-3.0", "GNU LESSER GENERAL PUBLIC LICENSE"),
        (gpl, "GPL-3.0", "GNU GENERAL PUBLIC LICENSE"),
    ):
        text = src.read_text(encoding="utf8")
        if heading not in text[:100] or "Version 3," not in text[:160]:
            raise ValueError(f"Check license text: {src}")
        shutil.copyfile(src, licenses / (name + ".txt"))
    shutil.copyfile(TOOLS / "desktop_windows.txt", licenses / "dependencies.txt")
    shutil.copyfile(ROOT / "docs/desktop_distribution.md", kit / "README.md")


def _launchers(kit):
    shutil.copyfile(TOOLS / "desktop_install.py", kit / "installer.py")
    for action in ("Install", "Uninstall"):
        (kit / (action + ".cmd")).write_text(
            '@echo off\nsetlocal\n"%~dp0runtime\\python.exe" -I -B "%~dp0installer.py" '
            + action.lower()
            + " %*\nif errorlevel 1 (\n  pause\n  exit /b 1\n)\n",
            encoding="ascii",
        )
    (kit / "EDA-Q.cmd").write_text(
        '@echo off\nsetlocal\nstart "EDA-Q" "%~dp0runtime\\pythonw.exe" -I -B -m edaq.desktop %*\n',
        encoding="ascii",
    )


def build(output, lgpl, offline):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or platform.machine() != "AMD64":
        raise SystemExit("Build with x64 CPython 3.12 on Windows.")
    if output.is_relative_to(ROOT) or output.exists() or output.suffix.lower() != ".zip":
        raise SystemExit("Choose a new .zip file outside the checkout.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="edaq-kit-") as temp:
        work = Path(temp)
        kit = work / "EDA-Q"
        kit.mkdir()
        runtime = kit / "runtime"
        _copy_runtime(runtime)
        site = runtime / "Lib/site-packages"
        _dependencies(work, site, offline)
        _licenses(kit, site, lgpl)
        _launchers(kit)
        files = {}
        for path in sorted(kit.rglob("*")):
            if not path.is_file():
                continue
            if path.is_symlink() or path.suffix == ".pyc" or "__pycache__" in path.parts:
                raise ValueError(path)
            if path.name not in {"Install.cmd", "Uninstall.cmd", "installer.py"}:
                files[path.relative_to(kit).as_posix()] = digest(path)
        (kit / MARKER).write_text(
            json.dumps({"python": platform.python_version(), "files": files}), encoding="utf8"
        )
        with zipfile.ZipFile(
            work / "kit.zip", "x", zipfile.ZIP_DEFLATED, compresslevel=2
        ) as archive:
            for path in sorted(kit.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(work))
        with output.open("xb") as dst, (work / "kit.zip").open("rb") as src:
            shutil.copyfileobj(src, dst)
    print(output, digest(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lgpl", type=Path, required=True, help="Local GNU LGPL version 3 text")
    parser.add_argument("--offline", action="store_true", help="Use the uv cache only")
    args = parser.parse_args()
    build(args.output.resolve(), args.lgpl, args.offline)
