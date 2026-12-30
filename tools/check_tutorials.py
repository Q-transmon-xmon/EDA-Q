"""Fail on missing usage examples, API drift, or notebooks not rerun after edits."""

import argparse
import ast
import json
import sys

from tutorial_api import (
    NOTEBOOKS,
    ROOT,
    digest,
    discover,
    group_digest,
    notebook_source,
    reference_source,
    support_digest,
)

sys.path.insert(0, str(ROOT))
from edaq._paths import tutorial_dir


def check(*, refresh=False, execution=True, root=ROOT):
    inventory = discover(root)
    folder = root / "tutorials"
    manifest = folder / "api_manifest.json"
    usage_path = folder / "api_usage.json"
    if not usage_path.is_file():
        return ["Missing tutorials/api_usage.json"]
    usages = json.loads(usage_path.read_text(encoding="utf-8"))
    errors = []
    missing = inventory["apis"].keys() - usages.keys()
    stale = usages.keys() - inventory["apis"].keys()
    errors += [f"Missing API usage: {name}" for name in sorted(missing)]
    errors += [f"Removed API still documented: {name}" for name in sorted(stale)]
    for name, usage in usages.items():
        if not usage.get("code", "").strip() or not usage.get("note", "").strip():
            errors.append(f"API needs code and a usage note: {name}")
        try:
            ast.parse(usage.get("code", ""))
        except SyntaxError as exc:
            errors.append(f"Invalid usage snippet for {name}: {exc}")
    old = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else None
    if refresh and not errors:
        manifest.write_text(
            json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    elif old != inventory:
        errors.append(
            "Public API/source changed. Review usage/examples, then run --refresh and rerun affected tutorials."
        )
    for group, name in NOTEBOOKS.items():
        path = folder / name
        if not path.is_file():
            errors.append(f"Missing notebook: {name}")
            continue
        nb = json.loads(path.read_text(encoding="utf-8"))
        if "last_execution" in nb.get("metadata", {}).get("edaq", {}) or any(
            c.get("outputs")
            or c.get("execution_count") is not None
            or "execution" in c.get("metadata", {})
            for c in nb["cells"]
        ):
            errors.append(f"{name}: clear notebook outputs and execution metadata")
            continue
        references = [
            c for c in nb["cells"] if "edaq-api-reference" in c.get("metadata", {}).get("tags", [])
        ]
        if not missing and (not refresh or not errors):
            expected_reference = reference_source(inventory, usages, group)
            if refresh:
                nb["cells"] = [c for c in nb["cells"] if c not in references]
                nb["cells"].append(
                    {
                        "cell_type": "markdown",
                        "id": "complete-api-reference",
                        "metadata": {"tags": ["edaq-api-reference"]},
                        "source": expected_reference.splitlines(keepends=True),
                    }
                )
                path.write_text(
                    json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
                )
            elif len(references) != 1 or "".join(references[0]["source"]) != expected_reference:
                errors.append(
                    f"{name}: API reference differs from api_usage.json; review and run --refresh"
                )
        if nb.get("metadata", {}).get("edaq", {}).get("group") != group:
            errors.append(f"Wrong module ownership in {name}")
        for index, cell in enumerate(nb["cells"]):
            if cell["cell_type"] == "code":
                try:
                    source = cell["source"]
                    ast.parse("".join(source) if isinstance(source, list) else source)
                except SyntaxError as exc:
                    errors.append(f"{name} cell {index + 1}: {exc}")
        if execution and not refresh:
            copy = tutorial_dir(root) / "executed" / name
            if not copy.is_file():
                errors.append(f"{name}: missing execution copy at {copy}")
                continue
            executed = json.loads(copy.read_text(encoding="utf-8"))
            if notebook_source(executed) != notebook_source(nb):
                errors.append(f"{name}: executed notebook source differs")
            run = executed.get("metadata", {}).get("edaq", {}).get("last_execution", {})
            expected = {
                "api_digest": group_digest(inventory, group),
                "support_digest": support_digest(root),
                "usage_digest": digest(
                    {
                        k: v
                        for k, v in usages.items()
                        if k in inventory["apis"] and inventory["apis"][k]["group"] == group
                    }
                ),
                "notebook_digest": notebook_source(nb),
            }
            for key, value in expected.items():
                if run.get(key) != value:
                    errors.append(
                        f"{name}: stale/missing {key}; run tools/run_tutorials.py --group {group}"
                    )
            code = [c for c in executed["cells"] if c["cell_type"] == "code"]
            if not run.get("passed") or any(c.get("execution_count") is None for c in code):
                errors.append(f"{name}: successful complete execution is required")
            if any(o.get("output_type") == "error" for c in code for o in c.get("outputs", [])):
                errors.append(f"{name}: saved error output")
    return errors


def main():
    parser = argparse.ArgumentParser(__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--require-execution", action="store_true", help="Verify local executed copies"
    )
    modes.add_argument(
        "--refresh",
        action="store_true",
        help="Refresh inventory after documenting every API; does not certify execution",
    )
    parser.add_argument(
        "--structure-only",
        action="store_true",
        help="Check inventory/examples without execution stamps",
    )
    args = parser.parse_args()
    if args.structure_only and args.require_execution:
        parser.error("--structure-only cannot be used with --require-execution")
    errors = check(refresh=args.refresh, execution=args.require_execution)
    if errors:
        for error in errors:
            print(error)
        return 1
    inv = discover()
    print(
        f"Tutorial API coverage: {len(inv['apis'])}/{len(inv['apis'])}; {len(NOTEBOOKS)} notebooks; checks passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
