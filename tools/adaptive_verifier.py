"""Opt-in pytest prioritization, including recent EDA-Q tool feedback."""

import math
import os
import sqlite3
from pathlib import Path

import pytest

from edaq.agent._experience import POLICY, journal_path, recent_failures

_KEY = f"edaq/verifier/{POLICY}"
_MODULES = {
    "edaq_circuit_solve": ("equivalent_circuit", "analysis_contracts"),
    "edaq_em_solve": ("electromagnetic", "ansys", "palace", "em_", "process_qualification"),
    "edaq_geosynth_plan": ("geosynth", "perimeter_fanout"),
    "edaq_project_create": ("layout_project", "project_v2", "topology_design"),
    "edaq_project_inspect": ("layout_project", "project_v2", "topology_design"),
    "edaq_layout_build": ("layout_project", "compiler", "ground_contact", "gds_holes"),
    "edaq_layout_verify": ("layout_project", "gds_holes", "ground_contact"),
}


def _priority(record, epoch, feedback):
    # After a failure, prior risk halves only on a completed passing run.
    age = min(epoch - record.get("last", 0), 10)
    cost = math.log1p(record.get("seconds", 0))
    return (
        4 * record.get("risk", 0)
        + 2 * bool(feedback)
        + (1 if not record else age / 10)
        - min(cost / 10, 0.5)
    )


def pytest_configure(config):
    if config.cache is None:
        raise pytest.UsageError("Adaptive prioritization requires pytest's cache provider")
    config.pluginmanager.register(_Scheduler(config))


class _Scheduler:
    def __init__(self, config):
        self.cache = config.cache
        saved = self.cache.get(_KEY, {})
        self.epoch = saved.get("epoch", 0) + 1
        self.records = saved.get("records", {})
        self.observations = {}
        self.feedback = {}
        workspace = Path(os.environ.get("EDAQ_AGENT_WORKSPACE") or Path.cwd()).expanduser()
        try:
            self.failures = recent_failures(journal_path(workspace))
        except (sqlite3.Error, ValueError, OSError) as exc:
            raise pytest.UsageError(f"Cannot load EDA-Q feedback: {exc}") from exc

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items):
        def priority(item):
            key = item.nodeid
            module = item.path.stem
            record = self.records.get(key, {})
            relevant = {
                tool: run_id
                for tool, run_id in self.failures.items()
                if module.startswith("test_agent_")
                or any(token in module for token in _MODULES.get(tool, ()))
            }
            self.feedback[key] = relevant
            return _priority(record, self.epoch, relevant != record.get("seen", {}) and relevant)

        items.sort(key=priority, reverse=True)

    def pytest_runtest_logreport(self, report):
        obs = self.observations.setdefault(report.nodeid, {})
        obs[report.when] = (report.outcome, report.duration)

    def pytest_sessionfinish(self):
        if not self.observations:
            return
        for key, phases in self.observations.items():
            results = {outcome for outcome, _ in phases.values()}
            failed = "failed" in results
            if not failed and (
                results != {"passed"} or set(phases) != {"setup", "call", "teardown"}
            ):
                continue
            prev = self.records.get(key, {})
            self.records[key] = {
                "risk": 0.5 * prev.get("risk", 0) + int(failed),
                "seconds": sum(duration for _, duration in phases.values()),
                "last": self.epoch,
                "seen": self.feedback.get(key, {}),
            }
        self.cache.set(_KEY, {"records": self.records, "epoch": self.epoch})
