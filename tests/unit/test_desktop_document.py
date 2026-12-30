"""The portable design can be edited and checked without a graphical session."""

import json

import pytest

from edaq.desktop._document import Document, edge_records, logical_snapshot, make_project
from edaq.layout.project import LayoutProject


def test_edit_roundtrip(tmp_path):
    doc = Document(make_project(rows=2, columns=2))
    initial = doc.project.document
    assert not doc.dirty
    doc.edit("delete", "C000")
    assert set(edge_records(doc.project.document, doc.profile)) == {"C001", "C002", "C003"}
    name = doc.edit("connect", "Q00", other="Q01")
    assert name == "C000"
    assert logical_snapshot(doc.project.document, doc.profile)["items"][name]["links"] == [
        "Q00",
        "Q01",
    ]
    with pytest.raises(ValueError, match="Duplicate"):
        doc.edit("connect", "Q01", other="Q00")
    assert len(doc.past) == 2
    doc.history()
    doc.history()
    assert doc.project.document == initial and not doc.dirty
    doc.history(True)
    doc.parameters("Q00", {"island_width": 0.00048})
    doc.place("Q00", [-0.0014, -0.0015])
    doc.configure("Example", 0.0032, "geosynth")
    assert not doc.future
    doc.edit("move", "Q00", [-1, 0])
    assert doc.spec["placement_m"]["Q00"] == [-0.0014, -0.0015]
    path = tmp_path / "工作工程.json"
    doc.save(path)
    assert not doc.dirty
    assert Document.load(path).project.document == doc.project.document
    assert LayoutProject.load(path).document == json.loads(path.read_text(encoding="utf-8"))
    doc.edit("delete", "Q00")
    assert "Q00" not in doc.spec["devices"]
    assert "Q00" not in doc.spec["placement_m"]
    assert all("Q00" not in e["edge"] for e in doc.spec["couplings"])
    assert doc.dirty
    doc.history()
    assert not doc.dirty
    doc.place("", None)
    assert "placement_m" not in doc.spec


def test_invalid_operation_is_atomic():
    doc = Document(make_project(rows=1, columns=1))
    original = doc.project
    for op in (
        lambda: doc.edit("delete", "Q00"),
        lambda: doc.edit("add", point=[0, 0]),
        lambda: doc.parameters("Q00", {"island_gap": float("nan")}),
        lambda: doc.configure("Bad Name", 1, "bands"),
        lambda: doc.edit("connect", "Q00", other="Q00"),
    ):
        with pytest.raises(ValueError):
            op()
        assert doc.project == original and not doc.past
    assert doc.edit("add", point=[1, 0]) == "Q01"
    assert doc.edit("connect", "Q00", other="Q01") == "C000"


def test_failed_save_preserves_last_version(tmp_path, monkeypatch):
    path = tmp_path / "grid.json"
    d = Document(make_project())
    d.save(path)
    before = path.read_bytes()
    d.edit("delete", "C001")

    def fail(*args):
        raise PermissionError("locked")

    monkeypatch.setattr("edaq.desktop._document.os.replace", fail)
    with pytest.raises(PermissionError):
        d.save(path)
    assert d.dirty and path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def test_dual_die_package_selection_is_undoable():
    d = Document(make_project(backend="qfoundry"))
    d.configure("Bumps", 0.003, "bands", package_layout="four_sides", bumps=True)
    assert d.spec["ground_bumps"] == {}
    assert d.spec["routing"]["package_layout"] == "four_sides"
    d.configure("Bumps", 0.003, "bands", bumps=False)
    assert "ground_bumps" not in d.spec
    d.history()
    assert "ground_bumps" in d.spec
    d.history()
    assert not d.dirty
    with pytest.raises(ValueError):
        Document(make_project()).configure("Ref", 0.003, "bands", bumps=True)


def test_model_assignment_and_edge_identity(tmp_path):
    doc = Document(make_project(rows=2, columns=2, backend="qfoundry"))
    doc.parameters("Q00", {"island_width": 425e-6})
    doc.assign_model("Q00", "qfoundry.squid")
    doc.assign_model("C001", "squid_bridge")
    doc.edit("delete", "C000")
    doc.save(tmp_path / "mapped.json")
    saved = Document.load(doc.path)
    assert saved.model("C001") == "squid_bridge"
    assert saved.model("Q00") == "qfoundry.squid"
    assert saved.spec["devices"]["Q00"]["options"]["island_width"] == 425e-6
    doc.history()
    doc.history()
    assert doc.model("C001") == "floating_bridge"
    reference = Document(make_project())
    with pytest.raises(ValueError):
        reference.assign_model("C001", "squid_bridge")
    assert not reference.dirty


@pytest.mark.parametrize(
    "field,value",
    [
        ("devices", {"Q00": "wrong type"}),
        ("routing", {"readout_frequencies": []}),
        ("couplings", [{"edge": ["Q00", "Q08"]}]),
        ("placement_m", {"Q00": [0, 1]}),
    ],
)
def test_invalid_profiles_rejected_before_replacing_the_view(field, value):
    data = make_project().document
    data["profiles"]["reference"][field] = value
    with pytest.raises(ValueError):
        Document(LayoutProject(data))


def test_multiple_profiles_preserved_on_open_and_save(tmp_path):
    data = make_project().document
    data["profiles"]["second"] = {"backend": "not_installed", "options": {"custom": [1, 2, 3]}}
    d = Document(LayoutProject(data))
    with pytest.raises(ValueError, match="另存"):
        d.edit("delete", "Q01")
    with pytest.raises(ValueError, match="另存"):
        d.edit("move", "Q00", [-1, 0])
    d.configure("New", 0.004, "bands")
    d.save(tmp_path / "multi.json")
    assert Document.load(d.path).spec["pitch_m"] == 0.004
    assert (
        Document.load(d.path).project.document["profiles"]["second"] == data["profiles"]["second"]
    )
