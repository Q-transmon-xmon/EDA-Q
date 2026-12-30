"""Execute maintained tutorials, retain outputs, and bind evidence to source/API revisions."""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import nbformat
from check_tutorials import check, tutorial_dir
from nbclient import NotebookClient
from tutorial_api import (
    NOTEBOOKS,
    ROOT,
    digest,
    discover,
    group_digest,
    notebook_source,
    support_digest,
)


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument(
        "--group",
        choices=NOTEBOOKS,
        action="append",
        help="Repeat for multiple modules; default all",
    )
    parser.add_argument("--timeout", type=int, default=600, help="Per-cell timeout in seconds")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8") if hasattr(sys.stdout, "reconfigure") else None
    errors = check(execution=False)
    if errors:
        raise SystemExit("\n".join(errors))
    inventory = discover()
    usages = json.loads((ROOT / "tutorials/api_usage.json").read_text(encoding="utf-8"))
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["EDAQ_TUTORIAL_PYTHON"] = sys.executable
    output = tutorial_dir(ROOT) / "executed"
    if output.resolve() != output:
        raise ValueError("Executed notebook directory must not be a link")
    output.mkdir(parents=True, exist_ok=True)
    print(f"Executed copies: {output}", flush=True)
    for group in args.group or NOTEBOOKS:
        path = ROOT / "tutorials" / NOTEBOOKS[group]
        nb = nbformat.read(path, as_version=4)
        path = output / path.name
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            raise ValueError(f"Refusing linked output: {path}")
        nb.metadata.edaq.pop("last_execution", None)
        started = time.perf_counter()
        print(f"[{group}] executing with {sys.executable}", flush=True)

        def progress(cell, cell_index, group=group, total=len(nb.cells), **kwargs):
            for output in cell.get("outputs", []):
                if output.output_type == "stream":
                    print(output.text[-1600:], flush=True)
            print(f"[{group}] cell {cell_index + 1}/{total} complete", flush=True)

        # Use this interpreter, independent of notebook kernel selection in VS Code.
        from jupyter_client import KernelManager

        manager = KernelManager(kernel_name="python3")
        manager.kernel_spec.argv = [
            sys.executable,
            "-m",
            "ipykernel_launcher",
            "-f",
            "{connection_file}",
        ]
        client = NotebookClient(
            nb,
            km=manager,
            timeout=args.timeout,
            resources={"metadata": {"path": str(ROOT)}},
            on_cell_executed=progress,
        )
        try:
            client.execute()
        except Exception:
            nbformat.write(nb, path)
            raise
        finally:
            if manager.has_kernel:
                manager.shutdown_kernel(now=True)
            manager.cleanup_resources()
        nb.metadata.edaq.last_execution = {
            "passed": True,
            "utc": datetime.now(timezone.utc).isoformat(),
            "python": sys.executable,
            "elapsed_s": round(time.perf_counter() - started, 2),
            "api_digest": group_digest(inventory, group),
            "support_digest": support_digest(),
            "usage_digest": digest(
                {k: v for k, v in usages.items() if inventory["apis"][k]["group"] == group}
            ),
            "notebook_digest": notebook_source(nb),
        }
        nbformat.validate(nb)
        nbformat.write(nb, path)
        print(f"[{group}] passed in {time.perf_counter() - started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
