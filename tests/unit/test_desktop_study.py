"""Physical provenance, candidate gating and solver failures without a desktop or license."""

import json
import sys

import pytest

from edaq.desktop._document import Document, make_project
from edaq.desktop._study import proposal_template, screen, subject
from edaq.desktop._study_em import differential_ff, evaluate_em
from edaq.desktop._study_tasks import candidate, run_study
from edaq.desktop._worker import snapshot
from edaq.interfaces.analysis import BackendUnavailable, Quantity


@pytest.fixture(scope="module")
def example():
    pytest.importorskip("klayout.db")
    doc = Document(make_project(rows=2, columns=2))
    doc.parameters("Q00", {"island_height": 220e-6})
    design = doc.project.make_design(doc.profile)
    data = snapshot(design, doc.project, doc.profile)
    return doc, design, data


@pytest.fixture
def task(example):
    doc, _, data = example
    return {
        "subject": subject(doc, data, "Q00"),
        "kind": "tune",
        "strategy": "local",
        "trials": 12,
        "settings": {
            "cap_ff": 70,
            "fixed_ff": 5,
            "ej_ghz": 15,
            "quality": 2e6,
            "dephase": 5000,
            "charge": 0,
            "goal": 5,
            "tol_mhz": 10,
        },
    }


def test_screen_and_rebuild_keep_input_immutable(task, example, tmp_path):
    doc, _, _ = example
    before = doc.project.document
    result = screen(task, tmp_path)
    best = result["run"]["best"]
    assert result["run"]["status"] == "target_met"
    assert result["run"]["history"][0]["metrics"]["spectrum.f01"]["value"] == pytest.approx(
        5.47042349
    )
    assert abs(result["spectrum"]["outputs"]["f01"]["value"] - 5) < 0.01
    assert result["coherence"]["evidence"]["source_request_id"] == result["spectrum"]["request_id"]
    assert best["decision"]["model"] == "local-capacitance-law"
    width = best["parameters"]["width"]
    job = {
        "study": {"subject": task["subject"], "kind": "validate", "width": width},
        "profile": doc.profile,
        "pdk_path": "",
        "study_folder": str(tmp_path / "evidence"),
    }
    report = run_study(job, doc.project, tmp_path)
    assert report["preview"]["items"]["Q00"]["attrs"]["island_width"] == pytest.approx(width)
    rebuilt = Document.load(tmp_path / "evidence" / "candidate.json")
    assert rebuilt.spec["devices"]["Q00"]["options"] == {
        "island_height": 220e-6,
        "island_width": width * 1e-6,
    }
    assert report["study"]["fabrication_released"] is False
    assert doc.project.document == before
    with pytest.raises(ValueError, match="原工程"):
        candidate(rebuilt.project, task["subject"], width)


def test_agent_packet_scope_and_step_guards(task, tmp_path):
    packet = proposal_template(task["subject"], task["settings"])
    packet["proposals"] = [
        {"design_variables": {"width": {"proposed": value}}, "rationale": "proposal"}
        for value in [999, 610]
    ]
    task.update(strategy="agent", packet=packet)
    history = screen(task, tmp_path)["run"]["history"]
    assert [row["parameters"]["width"] for row in history] == pytest.approx([500, 500, 560])
    assert history[1]["decision"]["decisions"]["width"]["gate"] == "bound_reject"
    assert history[2]["decision"]["decisions"]["width"]["gate"] == "step_limited"
    packet["proposals"][0]["design_variables"]["other"] = 1
    with pytest.raises(ValueError, match="width"):
        screen(task, tmp_path / "other")
    task["settings"]["goal"] = 4
    with pytest.raises(ValueError, match="智能体提案"):
        screen(task, tmp_path / "stale")


def test_verifier_uses_history_and_independent_target(task, tmp_path, monkeypatch):
    pytest.importorskip("jsonschema")
    monkeypatch.setenv("EDAQ_AGENT_WORKSPACE", str(tmp_path))
    task.update(kind="verify")
    failed = screen(task, tmp_path / "first")["verifier"]
    assert failed["checks"]["spectrum"] and not failed["checks"]["targets"]
    task["settings"]["cap_ff"] = 84.63
    passed = screen(task, tmp_path / "second")["verifier"]
    assert passed["passed"] and passed["plan"]["history_size"] == 1
    assert "targets" in passed["plan"]["risk"]


def test_differential_maxwell_reduction():
    # 40 fF to ground on each island, 10 fF between them.
    matrix = {f"C.{i}.{j}": Quantity(50 if i == j else -10, "fF") for i in (1, 2) for j in (1, 2)}
    assert differential_ff(matrix) == pytest.approx(30)
    matrix["C.2.1"] = Quantity(10, "fF")
    with pytest.raises(ValueError):
        differential_ff(matrix)


@pytest.mark.parametrize("backend", ["palace", "ansys", "comsol"])
def test_native_preparation_is_local_and_never_a_solve(
    task, example, backend, tmp_path, monkeypatch
):
    monkeypatch.delenv("EDAQ_AGENT_PALACE_COMMAND_JSON", raising=False)
    _, design, _ = example
    task.update(
        kind="prepare",
        em={"backend": backend, "mesh_um": 80, "margin_um": 250, "permittivity": 11.45},
    )
    result = evaluate_em(design, task, tmp_path, tmp_path)["em"]
    assert (
        result["status"] == "prepared" and len(result["conductors"]) == 2 and "result" not in result
    )
    native = json.loads((tmp_path / "em-request.json").read_text(encoding="utf8"))
    assert native["options"]["requested_backend"] == backend
    assert {r["component"] for r in native["model"]["geometry"]} == {"Q00"}
    assert native["model"]["center_m"] == pytest.approx([-0.0015, -0.0015])
    task["subject"]["layout"] = "stale"
    with pytest.raises(ValueError, match="版本"):
        evaluate_em(design, task, tmp_path, tmp_path)


@pytest.mark.parametrize("failed_solver", [False, True])
def test_missing_and_failed_solver_leave_no_success(
    task, example, tmp_path, monkeypatch, failed_solver
):
    doc, _, _ = example
    if failed_solver:
        pytest.importorskip("gmsh")
    command = (
        [sys.executable, "-c", "raise SystemExit(13)"]
        if failed_solver
        else [str(tmp_path / "absent")]
    )
    monkeypatch.setenv("EDAQ_AGENT_PALACE_COMMAND_JSON", json.dumps(command))
    task.update(
        kind="solve",
        em={"backend": "palace", "mesh_um": 80, "margin_um": 250, "permittivity": 11.45},
    )
    job = {
        "study": task,
        "profile": doc.profile,
        "study_folder": str(tmp_path / "evidence"),
        "pdk_path": "",
    }
    with pytest.raises(RuntimeError if failed_solver else BackendUnavailable, match="Palace"):
        run_study(job, doc.project, tmp_path)
    assert (tmp_path / "evidence" / "failure.json").exists()
    assert not (tmp_path / "evidence" / "report.json").exists()
    assert not any((tmp_path / "evidence").rglob("solution.mph"))
