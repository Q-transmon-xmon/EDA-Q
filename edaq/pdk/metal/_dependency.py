"""Recognize the supported Quantum Metal distribution before importing its runtime."""

import importlib.util
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from packaging.specifiers import SpecifierSet


def require_quantum_metal():
    supported = SpecifierSet(">=0.9,<0.10")
    try:
        installed = version("quantum-metal")
    except PackageNotFoundError:
        # A checkout on PYTHONPATH need not have installed package metadata.
        spec = importlib.util.find_spec("qiskit_metal")
        if spec and spec.origin:
            root = Path(spec.origin).resolve().parent
            metadata = root.parent.parent / "pyproject.toml"
            if root.parent.name == "src" and metadata.is_file():
                if sys.version_info >= (3, 11):
                    import tomllib
                else:
                    import tomli as tomllib
                with metadata.open("rb") as stream:
                    project = tomllib.load(stream).get("project", {})
                if (
                    project.get("name") == "quantum-metal"
                    and project.get("version", "") in supported
                ):
                    return
        raise ImportError(
            "Install edaq[metal] in an isolated environment. The legacy qiskit-metal distribution cannot run this adapter."
        ) from None
    if installed not in supported:
        raise ImportError(
            f"Quantum Metal {installed} is installed; edaq[metal] requires {supported}"
        )
