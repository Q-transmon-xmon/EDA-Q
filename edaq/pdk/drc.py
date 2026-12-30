"""Execute the original QFoundry KLayout deck on a single exported die."""

import hashlib
import math
import re
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import klayout.db as kdb
import klayout.rdb as krdb


def run_qfoundry_drc(
    layout_path: str | Path,
    report_path: str | Path,
    *,
    pdk_path: str | Path,
    executable: str | Path = "klayout",
    cell: str,
    size_m: tuple[float, float],
    timeout: float = 300,
) -> dict:
    """Run QFoundry's original rule body and return its KLayout report evidence.

    The adapter supplies batch I/O and, when absent, layer 99/0 from the
    declared die outline. Other missing process inputs are left to the deck.
    """
    layout_path, report_path = Path(layout_path).resolve(), Path(report_path).resolve()
    deck = Path(pdk_path) / "qfoundry/tech/drc/drc_qfoundry.lydrc"
    deck_bytes = deck.read_bytes()
    if len(size_m) != 2 or any(not math.isfinite(v) or v <= 0 for v in size_m):
        raise ValueError("DRC requires two finite positive die dimensions")
    code = ElementTree.fromstring(deck_bytes).findtext("text")
    if code is None or re.search(r"(?m)^\s*source\s*\(", code):
        raise ValueError("Unrecognized QFoundry DRC deck input")
    code, exchanges = re.subn(
        r'(?m)^report\("qfoundry-PDK DRC"\)\s*$',
        'report("qfoundry-PDK DRC", $edaq_report)',
        code,
    )
    if exchanges != 1 or "floorPlan =input(99)" not in code:
        raise ValueError("QFoundry DRC deck changed its batch output or outline contract")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.unlink(missing_ok=True)
    with TemporaryDirectory(prefix=".drc-", dir=report_path.parent) as temp:
        work = Path(temp)
        layout = kdb.Layout()
        layout.read(str(layout_path))
        top = layout.cell(cell)
        if top is None:
            raise ValueError(f"DRC input has no cell {cell!r}")
        floor_layer = layout.layer(99, 0)
        derived_outline = kdb.Region(top.begin_shapes_rec(floor_layer)).is_empty()
        source = layout_path
        if derived_outline:
            half_x, half_y = (round(v * 5e5 / layout.dbu) for v in size_m)
            top.shapes(floor_layer).insert(kdb.Box(-half_x, -half_y, half_x, half_y))
            source = work / "input.oas"
            layout.write(str(source))
        macro = work / "qfoundry.drc"
        macro.write_text("source($edaq_input, $edaq_cell)\n" + code, encoding="utf-8")
        try:
            result = subprocess.run(
                [
                    str(executable),
                    "-b",
                    "-r",
                    str(macro),
                    "-rd",
                    f"edaq_input={source}",
                    "-rd",
                    f"edaq_cell={cell}",
                    "-rd",
                    f"edaq_report={report_path}",
                ],
                cwd=work,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "passed": False,
                "status": "backend_error",
                "error": str(exc),
                "deck_sha256": hashlib.sha256(deck_bytes).hexdigest(),
            }
        if result.returncode or not report_path.is_file():
            report_path.unlink(missing_ok=True)
            return {
                "passed": False,
                "status": "backend_error",
                "error": (result.stderr or result.stdout or f"KLayout exit {result.returncode}")[
                    -4000:
                ],
                "deck_sha256": hashlib.sha256(deck_bytes).hexdigest(),
            }
    database = krdb.ReportDatabase("QFoundry")
    database.load(str(report_path))
    count = database.num_items()
    categories = Counter(
        (item.text or "").strip("'")
        for item in ElementTree.parse(report_path).findall("./items/item/category")
    )
    return {
        "passed": count == 0,
        "status": "clean" if not count else "violations",
        "violations": count,
        "categories": dict(sorted(categories.items())),
        "report": report_path.name,
        "deck": deck.name,
        "deck_sha256": hashlib.sha256(deck_bytes).hexdigest(),
        "derived_die_outline": derived_outline,
        "cell": cell,
    }
