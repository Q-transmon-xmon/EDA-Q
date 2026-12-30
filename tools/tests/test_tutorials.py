"""Regression checks for documentation drift detection, without product imports."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_tutorials import check
from tutorial_api import NOTEBOOKS, digest, discover, group_digest, notebook_source, support_digest


class TutorialSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.executed = self.root / "local/executed"
        self.executed.mkdir(parents=True)
        config = patch("check_tutorials.tutorial_dir", return_value=self.executed.parent)
        config.start()
        self.addCleanup(config.stop)
        (self.root / "edaq").mkdir()
        self.source = self.root / "edaq/topology.py"
        self.source.write_text(
            "def grid(count=2):\n    return list(range(count))\n", encoding="utf-8"
        )
        self.folder = self.root / "tutorials"
        self.folder.mkdir()
        (self.folder / "_support.py").write_text("# presentation v1\n", encoding="utf-8")
        self.usages = {"edaq.topology.grid": {"code": "grid(count=3)", "note": "Three nodes"}}
        self.write_json("api_usage.json", self.usages)
        for group, name in NOTEBOOKS.items():
            self.write_json(
                name,
                {
                    "metadata": {"edaq": {"group": group}},
                    "cells": [
                        {
                            "cell_type": "code",
                            "source": ["assert 1 + 1 == 2\n"],
                            "execution_count": None,
                            "outputs": [],
                        }
                    ],
                },
            )
        self.assertEqual(check(refresh=True, root=self.root), [])
        self.certify()

    def write_json(self, name, value):
        (self.folder / name).write_text(json.dumps(value), encoding="utf-8")

    def certify(self):
        inventory = discover(self.root)
        for group, name in NOTEBOOKS.items():
            path = self.folder / name
            nb = json.loads(path.read_text(encoding="utf-8"))
            nb["metadata"]["edaq"]["last_execution"] = {
                "passed": True,
                "api_digest": group_digest(inventory, group),
                "support_digest": support_digest(self.root),
                "usage_digest": digest(
                    {k: v for k, v in self.usages.items() if inventory["apis"][k]["group"] == group}
                ),
                "notebook_digest": notebook_source(nb),
            }
            nb["cells"][0]["execution_count"] = 1
            (self.executed / name).write_text(json.dumps(nb), encoding="utf-8")

    def test_current_tutorials_pass(self):
        self.assertEqual(check(root=self.root), [])

    def test_clean_download_and_accidental_execution(self):
        name = NOTEBOOKS["topology"]
        copy = self.executed / name
        content = copy.read_bytes()
        copy.unlink()
        self.assertEqual(check(root=self.root, execution=False), [])
        self.assertTrue(any("missing execution" in e for e in check(root=self.root)))
        (self.folder / name).write_bytes(content)
        self.assertTrue(any("clear notebook" in e for e in check(root=self.root, execution=False)))

    def test_protocol_ellipsis_is_serializable(self):
        self.source.write_text("def grid(count=2):\n    ...\n", encoding="utf-8")
        self.assertEqual(check(refresh=True, root=self.root), [])

    def test_new_api_requires_usage(self):
        with self.source.open("a", encoding="utf-8") as stream:
            stream.write("\ndef hex_grid():\n    return []\n")
        errors = check(refresh=True, root=self.root)
        self.assertTrue(any("Missing API usage: edaq.topology.hex_grid" in e for e in errors))

    def test_removed_api_requires_cleanup(self):
        self.source.write_text("", encoding="utf-8")
        self.assertTrue(any("Removed API still documented" in e for e in check(root=self.root)))

    def test_implementation_change_requires_rerun_after_refresh(self):
        self.source.write_text(
            "def grid(count=2):\n    return list(range(count + 1))\n", encoding="utf-8"
        )
        self.assertEqual(check(refresh=True, root=self.root), [])
        self.assertTrue(any("stale/missing api_digest" in e for e in check(root=self.root)))

    def test_usage_change_requires_reference_refresh_and_rerun(self):
        self.usages["edaq.topology.grid"]["code"] = "grid(count=5)"
        self.write_json("api_usage.json", self.usages)
        errors = check(root=self.root)
        self.assertTrue(any("API reference differs" in e for e in errors))
        self.assertTrue(any("stale/missing usage_digest" in e for e in errors))

    def test_invalid_usage_does_not_rewrite_notebooks(self):
        path = self.folder / NOTEBOOKS["topology"]
        before = path.read_bytes()
        self.usages["edaq.topology.grid"]["code"] = "grid("
        self.write_json("api_usage.json", self.usages)
        self.assertTrue(
            any("Invalid usage snippet" in e for e in check(refresh=True, root=self.root))
        )
        self.assertEqual(path.read_bytes(), before)

    def test_shared_support_change_requires_all_reruns(self):
        (self.folder / "_support.py").write_text("# presentation v2\n", encoding="utf-8")
        errors = check(root=self.root)
        self.assertEqual(sum("stale/missing support_digest" in e for e in errors), len(NOTEBOOKS))

    def test_missing_or_error_output_is_rejected(self):
        name = NOTEBOOKS["topology"]
        nb = json.loads((self.executed / name).read_text(encoding="utf-8"))
        nb["cells"][0]["execution_count"] = None
        nb["cells"][0]["outputs"] = [{"output_type": "error", "ename": "RuntimeError"}]
        (self.executed / name).write_text(json.dumps(nb), encoding="utf-8")
        errors = check(root=self.root)
        self.assertTrue(any("successful complete execution is required" in e for e in errors))
        self.assertTrue(any("saved error output" in e for e in errors))

    def test_notebook_edit_invalidates_run(self):
        name = NOTEBOOKS["topology"]
        nb = json.loads((self.folder / name).read_text(encoding="utf-8"))
        nb["cells"][0]["source"] = ["assert 2 + 2 == 4\n"]
        self.write_json(name, nb)
        self.assertTrue(any("stale/missing notebook_digest" in e for e in check(root=self.root)))


if __name__ == "__main__":
    unittest.main()
