"""Run repeatable quality checks with the active Python environment."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from edaq._paths import state_dir  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--quick", action="store_true", help="Unit and tutorial-tool tests only")
    parser.add_argument(
        "--execute-tutorials", action="store_true", help="Execute all maintained notebooks"
    )
    parser.add_argument("--types", action="store_true", help="Also enforce the current mypy checks")
    parser.add_argument(
        "--adaptive",
        action="store_true",
        help="Prioritize recent test and Harness failures without filtering the selected tests",
    )
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    base = state_dir(ROOT)
    output = base / "check-project"
    output.mkdir(parents=True, exist_ok=True)
    environment = dict(
        os.environ,
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
        RUFF_CACHE_DIR=str(base / "ruff"),
        MYPY_CACHE_DIR=str(base / "mypy"),
        COVERAGE_FILE=str(output / ".coverage"),
    )
    tests = "tests/unit" if args.quick else "tests"
    steps = [
        ("lint", ["-m", "ruff", "check", "edaq", "tests", "tools"]),
        ("format", ["-m", "black", "--check", "edaq", "tests", "tools"]),
        (
            "tests",
            [
                "-m",
                "pytest",
                *(["-p", "tools.adaptive_verifier"] if args.adaptive else []),
                tests,
                "tools/tests",
                "-ra",
                "--durations=20",
                "-o",
                f"cache_dir={base / 'pytest-cache'}",
                f"--basetemp={tempfile.mkdtemp(prefix='pytest-',dir=output)}",
                f"--junitxml={output / 'tests.xml'}",
                f"--cov-report=html:{output / 'html'}",
                f"--cov-report=xml:{output / 'coverage.xml'}",
            ],
        ),
    ]
    if args.execute_tutorials:
        steps.append(("tutorial-execution", ["tools/run_tutorials.py"]))
    flags = ["--require-execution"] if args.execute_tutorials else []
    steps.append(("tutorial-sync", ["tools/check_tutorials.py", *flags]))
    if args.types:
        steps.append(("types", ["-m", "mypy", "edaq"]))
    steps.append(("source-clean", ["tools/check_clean.py"]))
    print(f"Python: {sys.executable}\nLogs: {output}", flush=True)
    for name, command in steps:
        print(f"\n[{name}] starting", flush=True)
        with (output / f"{name}.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [sys.executable, "-u", *command],
                cwd=ROOT,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            for line in process.stdout:
                log.write(line)
                log.flush()
                print(line, end="", flush=True)
            code = process.wait()
        if code:
            print(f"[{name}] failed ({code}); see {output / (name + '.log')}", flush=True)
            return code
        print(f"[{name}] passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
