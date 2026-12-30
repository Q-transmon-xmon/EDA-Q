"""Offline QPDK geometry checks and explicit access to the hosted upstream deck."""

import hashlib
import math
import subprocess
from collections import Counter
from importlib import import_module
from pathlib import Path

_LOCAL_DECK = Path(__file__).with_name("geometry.drc")
_LOCAL_RULES = tuple(
    f"{layer}.{rule}.1" for layer in ("M1", "M2", "MB", "MB2") for rule in ("W", "S")
) + ("NBTHIN.W.1", "NBTHIN.S.1", "JJ.W.1")


def _run(command, report_path, timeout, **evidence) -> dict:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.unlink(missing_ok=True)
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if result.returncode or not report_path.is_file():
            raise RuntimeError(
                (result.stderr or result.stdout or f"DRC exit code {result.returncode}")[-4000:]
            )
        database = import_module("klayout.rdb").ReportDatabase("QPDK")
        database.load(str(report_path))
        count = database.num_items()
        categories = Counter(
            database.category_by_id(item.category_id()).path().strip("'")
            for item in database.each_item()
        )
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        report_path.unlink(missing_ok=True)
        return {**evidence, "passed": False, "status": "backend_error", "error": str(exc)}
    return {
        **evidence,
        "passed": count == 0,
        "status": "clean" if count == 0 else "violations",
        "violations": count,
        "categories": dict(sorted(categories.items())),
        "report": report_path.name,
    }


def run_qpdk_drc(
    layout_path: str | Path,
    report_path: str | Path,
    *,
    cell: str,
    size_m: tuple[float, float],
    pdk_path: str | Path = "",
    executable: str | Path = "klayout",
    timeout: float = 300,
) -> dict:
    """Run EDA-Q's local subset of the published QPDK geometry rules."""
    if len(size_m) != 2 or any(not math.isfinite(v) or v <= 0 for v in size_m):
        raise ValueError("QPDK DRC requires two finite positive die dimensions")
    layout_path, report_path = Path(layout_path).resolve(), Path(report_path).resolve()
    if layout_path == report_path:
        raise ValueError("DRC input and report must use distinct paths")
    layout = import_module("klayout.db").Layout()
    layout.read(str(layout_path))
    if layout.cell(cell) is None:
        raise ValueError(f"DRC input has no cell {cell!r}")
    half_x, half_y = (v * 5e5 for v in size_m)
    return _run(
        [
            str(executable),
            "-b",
            "-r",
            str(_LOCAL_DECK),
            "-rd",
            f"edaq_input={layout_path}",
            "-rd",
            f"edaq_cell={cell}",
            "-rd",
            f"edaq_report={report_path}",
            "-rd",
            f"edaq_half_x={half_x}",
            "-rd",
            f"edaq_half_y={half_y}",
        ],
        report_path,
        timeout,
        scope="edaq_local_geometry",
        rules=list(_LOCAL_RULES),
        deck=_LOCAL_DECK.name,
        deck_sha256=hashlib.sha256(_LOCAL_DECK.read_bytes()).hexdigest(),
        cell=cell,
    )


def run_qpdk_hosted_drc(
    layout_path: str | Path,
    report_path: str | Path,
    *,
    project: str,
    process: str = "default",
    executable: str | Path = "gfp",
    timeout: float = 300,
) -> dict:
    """Submit a GDS to an explicitly selected, authenticated GDSFactory+ project."""
    if not project.strip() or project.startswith("-"):
        raise ValueError("Select a GDSFactory+ project configured for QPDK")
    if process not in {"default", "design", "tapeout"}:
        raise ValueError("QPDK hosted process must be default, design or tapeout")
    layout_path, report_path = Path(layout_path).resolve(), Path(report_path).resolve()
    if layout_path == report_path or layout_path.suffix.lower() != ".gds":
        raise ValueError("Hosted QPDK DRC requires a GDS input and a distinct report path")
    return _run(
        [
            str(executable),
            "check",
            "drc",
            str(layout_path),
            "--project",
            project,
            "--process",
            process,
            "--outpath",
            str(report_path),
        ],
        report_path,
        timeout,
        scope="gdsfactory_plus_hosted",
        project=project,
        process=process,
    )
