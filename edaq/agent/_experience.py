"""Local event journal and deterministic, reversible playbook projection."""

from __future__ import annotations

import json
import sqlite3
import stat
import uuid
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

from edaq import __version__
from edaq._paths import state_dir

POLICY = f"{__version__}/harness-1"
_WINDOW = 256


def journal_path(workspace: Path) -> Path:
    root = workspace.resolve()
    if (root / "edaq/agent/_experience.py").is_file() and (root / "pyproject.toml").is_file():
        root = state_dir(root)
    path = root / ".edaq" / "experience.sqlite3"
    # Windows can return a different spelling from resolve() while SQLite has
    # the file open. Check link metadata on both components without following it.
    for component in (path.parent, path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("Keep the experience journal inside the workspace without links")
    return path


def _connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
                seq INTEGER PRIMARY KEY, id TEXT UNIQUE, policy TEXT, tool TEXT, scope TEXT,
                passed INTEGER, event TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP
            )""")
        db.execute("CREATE INDEX IF NOT EXISTS by_scope ON runs(scope, seq)")
    except sqlite3.Error:
        db.close()
        raise
    return db


def history(path, scope):
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        # Another process may have created the file but not yet committed its schema.
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'"
        ).fetchone():
            return []
        rows = db.execute(
            "SELECT id, event FROM runs WHERE policy=? AND scope=? ORDER BY seq DESC LIMIT ?",
            (POLICY, scope, _WINDOW),
        )
        return [dict(json.loads(data), run_id=run_id) for run_id, data in rows]


def append(path, tool, scope, event):
    run_id = uuid.uuid4().hex
    with closing(_connect(path)) as db, db:
        db.execute(
            "INSERT INTO runs(id,policy,tool,scope,passed,event) VALUES(?,?,?,?,?,?)",
            (run_id, POLICY, tool, scope, event["passed"], json.dumps(event, allow_nan=False)),
        )
        db.execute("DELETE FROM runs WHERE seq <= (SELECT MAX(seq) - 8192 FROM runs)")
    return run_id


def recent_failures(path):
    """Expose only recent tool names and opaque failure IDs to the regression scheduler."""
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'"
        ).fetchone():
            return {}
        rows = db.execute(
            "SELECT tool,id,passed FROM runs WHERE policy=? ORDER BY seq DESC LIMIT 64",
            (POLICY,),
        )
        latest: dict[str, str] = {}
        for tool, run_id, passed in rows:
            if not passed:
                latest.setdefault(tool, run_id)
        return latest


def risks(events):
    """Decay a finding only when that check actually ran again."""
    scores: dict[str, float] = defaultdict(float)
    for event in reversed(events):
        for name, passed in event["checks"].items():
            scores[name] = scores[name] * 0.5 + (0 if passed else 1)
    return {name: round(score, 4) for name, score in scores.items() if score >= 0.0625}


def playbook(events):
    """Only an independently checked, distinct input can corroborate a recipe.

    Reading newest first, stop accumulating positive evidence at the most
    recent counterexample for each recipe. A subsequent failure withdraws it.
    """
    cards: dict[str, dict[str, Any]] = {}
    blocked = set()
    for event in events:
        recipe = event["recipe"]
        key = json.dumps(recipe, sort_keys=True)
        if key in blocked:
            continue
        if not event["passed"]:
            blocked.add(key)
            continue
        card = cards.setdefault(
            key,
            {
                "recipe": recipe,
                "inputs": set(),
                "repairs": [],
                "evidence": event["run_id"],
                "evidence_digest": event.get("evidence_digest"),
            },
        )
        card["inputs"].add(event["case"])
        if (
            event.get("repair")
            and event["repair"]["changes"]
            and event["repair"] not in card["repairs"]
        ):
            card["repairs"].append(event["repair"])
    ranked = []
    for card in cards.values():
        count = len(card.pop("inputs"))
        card["distinct_cases"] = count
        card["status"] = "verified" if count >= 2 else "candidate"
        card["repairs"] = card["repairs"][:3]
        ranked.append(card)
    return sorted(ranked, key=lambda c: c["distinct_cases"], reverse=True)[:5]
