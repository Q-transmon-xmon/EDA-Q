"""User-facing failures must leave an editable, consistent design."""

import logging

import pytest
from pandas.testing import assert_frame_equal
from shapely.geometry import box

from edaq.core import Component, Design, Param
from edaq.core.parameters import parse_options
from edaq.utils.logger import get_logger, set_log_level


class _EditableDevice(Component):
    width = Param("Length", "Width", default="10um")
    fail = Param("Boolean", "Fail during build", default=False)
    expose_port = Param("Boolean", "Expose wire endpoint", default=True)
    labels = Param("List", "Independent instance labels", default=[])

    def make(self):
        self.add_geometry(box(0, 0, self.width, 10e-6), "base_metal")
        if self.expose_port:
            self.add_terminal("wire", (self.width, 0), 0, unused="external")
        self.add_refpoint("center", (self.width / 2, 5e-6))
        if self.fail:
            self.design.add_net("partial", "drive", [(self.name, "wire")], chip="main")
            raise ValueError("requested build failure")

    def get_contact_points(self):
        return {"wire": (self.width, 0)}


def test_failed_update_restores_options_geometry_ports_and_connections():
    design = Design()
    item = design.add_component(_EditableDevice, "device")
    design.add_net("kept", "drive", [(item.name, "wire")], chip="main")
    geometry = design.geometry.polygons.copy(deep=True)
    terminal = item.get_terminal("wire")
    with pytest.raises(ValueError, match="requested build failure"):
        item.update_options(width="20um", fail=True)
    assert item.width == pytest.approx(10e-6)
    assert item.fail is False
    assert item.get_terminal("wire") == terminal
    assert item.ports.get("wire")["position"] == terminal.position
    assert item.refpoints["center"] == pytest.approx((5e-6, 5e-6))
    assert_frame_equal(design.geometry.polygons, geometry)
    assert set(design.connectivity.nets) == {"kept"}
    assert design.connectivity.validate() == []


@pytest.mark.parametrize("options", [{"fail": True}, {"widht": "20um"}])
def test_failed_overwrite_restores_original_component(options):
    design = Design()
    original = design.add_component(_EditableDevice, "device")
    design.add_net("kept", "drive", [(original.name, "wire")], chip="main")
    geometry = design.geometry.polygons.copy(deep=True)
    with pytest.raises(ValueError):
        design.add_component(_EditableDevice, "device", overwrite=True, **options)
    assert design.get_component("device") is original
    assert set(design.connectivity.nets) == {"kept"}
    assert_frame_equal(design.geometry.polygons, geometry)


def test_failed_new_build_cleans_partial_net_and_geometry():
    design = Design()
    with pytest.raises(ValueError, match="requested build failure"):
        design.add_component(_EditableDevice, "bad", fail=True)
    assert design.components == {}
    assert design.geometry.polygons.empty
    assert design.connectivity.nets == {}


def test_delete_removes_only_incident_connections():
    design = Design()
    for name in ("a", "b", "c"):
        design.add_component(_EditableDevice, name)
    design.add_net("ab", "drive", [("a", "wire"), ("b", "wire")], chip="main")
    design.add_net("c", "drive", [("c", "wire")], chip="main")
    design.add_capacitive_link("ab_cap", ("a", "wire"), ("b", "wire"))
    design.connectivity.add_field_link(
        "ab_field", ("a", "wire"), ("b", "wire"), kind="planar_inductive"
    )
    design.delete_component("a")
    assert set(design.connectivity.nets) == {"c"}
    assert design.connectivity.capacitive_links == {}
    assert design.connectivity.field_links == {}
    assert design.connectivity.validate() == []


def test_delete_distinguishes_same_name_in_independent_link_registries():
    design = Design()
    for name in ("a", "b", "c"):
        design.add_component(_EditableDevice, name)
    kept = design.add_capacitive_link("link", ("b", "wire"), ("c", "wire"))
    design.connectivity.add_field_link(
        "link", ("a", "wire"), ("b", "wire"), kind="planar_inductive"
    )
    design.delete_component("a")
    assert design.connectivity.capacitive_links == {"link": kept}
    assert design.connectivity.field_links == {}


@pytest.mark.parametrize("change", [{"width": "20um"}, {"expose_port": False}])
@pytest.mark.parametrize("operation", ["update", "replace"])
def test_connected_edit_rolls_back_incompatible_terminal(change, operation):
    design = Design()
    device = design.add_component(_EditableDevice, "device")
    design.add_net("wire", "drive", [("device", "wire")], chip="main")
    before = design.geometry.polygons.copy()
    with pytest.raises(ValueError, match=r"device\.wire.*nets/wire"):
        if operation == "update":
            device.update_options(**change)
        else:
            design.add_component(_EditableDevice, "device", overwrite=True, **change)
    assert design.get_component("device") is device
    assert device.width == pytest.approx(10e-6)
    assert_frame_equal(design.geometry.polygons, before)
    assert design.connectivity.validate() == []


def test_compatible_replacement_keeps_connections():
    design = Design()
    design.add_component(_EditableDevice, "device")
    net = design.add_net("wire", "drive", [("device", "wire")], chip="main")
    result = design.add_component(_EditableDevice, "device", overwrite=True, labels=["new"])
    assert result.labels == ["new"]
    assert design.connectivity.nets["wire"] is net
    assert design.connectivity.validate() == []


def test_unknown_parameter_is_actionable_and_does_not_modify_design():
    design = Design()
    with pytest.raises(ValueError, match="unknown options.*widht.*Available parameters.*width"):
        design.add_component(_EditableDevice, "bad", widht="20um")
    assert design.components == {}
    assert design.geometry.polygons.empty


def test_mutable_parameter_defaults_and_inputs_are_isolated():
    design = Design()
    supplied = ["original"]
    a = design.add_component(_EditableDevice, "a", labels=supplied)
    b = design.add_component(_EditableDevice, "b")
    c = design.add_component(_EditableDevice, "c")
    supplied.append("outside")
    b.labels.append("inside")
    assert a.labels == ["original"]
    assert c.labels == []
    assert _EditableDevice.labels.default == []


@pytest.mark.parametrize(
    "value,expected", [("false", False), ("0", False), ("true", True), ("on", True)]
)
def test_boolean_strings_have_explicit_meaning(value, expected):
    assert parse_options(_EditableDevice, {"fail": value})["fail"] is expected


def test_invalid_boolean_is_rejected():
    with pytest.raises(ValueError, match="boolean"):
        parse_options(_EditableDevice, {"fail": "maybe"})


def test_metadata_does_not_mutate_callers_dictionary():
    metadata = {"project": "example"}
    Design(metadata=metadata)
    assert metadata == {"project": "example"}


def test_library_logging_respects_application_and_package_levels(caplog):
    logger = get_logger("edaq.tests.user_workflow")
    previous = logging.getLogger("edaq").level
    try:
        set_log_level(logging.ERROR)
        with caplog.at_level(logging.DEBUG):
            logger.info("hidden user workflow message")
            logger.error("visible user workflow message")
        assert "hidden user workflow message" not in caplog.text
        assert "visible user workflow message" in caplog.text
        assert logger.handlers == []
    finally:
        set_log_level(previous)
