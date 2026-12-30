"""Contact envelopes must fit both dies and cover every actual ground island."""

import copy
from types import SimpleNamespace

import pytest
from shapely.geometry import box

pytest.importorskip("klayout.db")

from edaq.layout.metal_ground import plan_ground_contacts, verify_ground_contacts


def ground_fixture():
    design = SimpleNamespace(chips={chip: {"size": (2e-3, 2e-3)} for chip in ("main", "carrier")})
    rows = {
        "split": [
            {
                "chip": "main",
                "helper": False,
                "subtract": True,
                "layer": 1,
                "geometry": box(-10e-6, -1e-3, 10e-6, 1e-3),
            }
        ]
    }
    return design, rows


def test_geometric_reservations_cover_islands_without_creating_contacts():
    design, rows = ground_fixture()
    plan = plan_ground_contacts(design, rows)
    report = verify_ground_contacts(design, rows, plan)
    assert report["geometry_passed"], report["errors"]
    assert report["reserved_contact_pairs"] == 4
    assert report["region_contact_counts"] == {"main": [2, 2], "carrier": [4]}
    assert report["projected_ground_graph_connected"]
    assert not report["physical_contacts_created"]
    assert not report["bonding_qualified"]


def test_moved_missing_and_stale_contact_plan_are_rejected():
    design, rows = ground_fixture()
    plan = plan_ground_contacts(design, rows)
    moved = copy.deepcopy(plan)
    moved["contacts"][0]["position_m"] = (0, 0)
    assert any("misses ground" in e for e in verify_ground_contacts(design, rows, moved)["errors"])
    missing = copy.deepcopy(plan)
    missing["contacts"].pop()
    assert any(
        "reserved contacts" in e for e in verify_ground_contacts(design, rows, missing)["errors"]
    )
    rows["split"][0]["geometry"] = box(-15e-6, -1e-3, 15e-6, 1e-3)
    assert any(
        "another geometry revision" in e
        for e in verify_ground_contacts(design, rows, plan)["errors"]
    )
