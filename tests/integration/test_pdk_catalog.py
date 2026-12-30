"""All shipped native PDK cells, explicit semantic bindings and exact readback."""

import importlib.util
import math

import pytest

pytest.importorskip("klayout.db")
if importlib.util.find_spec("kqcircuits") is None:
    pytest.skip("Install KQCircuits to run native integration tests", allow_module_level=True)

from edaq.core import Design
from edaq.devices.pdk_component import PDKComponent, native_component_library
from edaq.pdk.providers import QFoundryProvider
from edaq.pdk.verification import verify_catalog


@pytest.fixture(scope="module")
def provider():
    try:
        return QFoundryProvider()
    except FileNotFoundError:
        pytest.skip("Supplied QFoundry PDK is unavailable")


def test_all_shipped_native_cells_generate_and_roundtrip(provider, tmp_path):
    report = verify_catalog(provider.catalog, tmp_path)
    assert report["shipped_passed"], [r for r in report["elements"] if not r["passed"]]
    assert {
        "chips",
        "elements",
        "junctions",
        "qubits",
        "__development__",
        "fixed_cells",
        "static_cells",
    } <= {element.category for element in provider.catalog.elements.values()}
    assert report["shipped_elements"] == 18
    # The upstream alignment file contains an intentionally empty TOP as well as actual marks.
    assert [r["element"] for r in report["elements"] if r["status"] == "source_empty"] == [
        "qfoundry.static_cells.AlignementMarks.TOP"
    ]
    assert (tmp_path / "manifest.json").is_file()


def test_native_pin_transform_units_and_explicit_bindings(provider):
    identifier = "qfoundry.elements.Port"
    artifact = provider.catalog.create(identifier)
    pin = artifact.ports()[0]
    raw = Design("native_port", pdk=provider)
    component = raw.add_component(
        PDKComponent, "port", element=identifier, pos_x="1mm", pos_y="2mm", rotation="90deg"
    )
    terminal = component.get_terminal(pin["name"])
    assert terminal.interface == "native_pin" and not terminal.capabilities
    assert (
        math.dist(terminal.position, (1e-3 - pin["position"][1], 2e-3 + pin["position"][0])) < 1e-12
    )
    assert terminal.direction == pytest.approx((pin["direction"] + 90) % 360)
    assert terminal.width == pin["width"]
    library = native_component_library(provider)
    bound = library.devices[identifier].create(
        raw,
        "bound",
        layer_bindings={"1/4": {"semantic": "pin_marker", "helper": True}},
        terminal_bindings={
            pin["name"]: {"role": "drive", "interface": "electrical", "unused": "required"}
        },
    )
    assert bound.get_terminal(pin["name"]).supports("drive", "electrical")
    rows = raw.geometry.polygons
    assert any((rows.component_name == "bound") & (rows.layer == "pin_marker") & rows.helper)
    with pytest.raises(ValueError, match="Unknown native PDK parameters"):
        provider.catalog.create(identifier, mistyped_width=10)
    with pytest.raises(ValueError, match="absent native pin"):
        raw.add_component(PDKComponent, "bad", element=identifier, terminal_bindings={"typo": {}})
    assert "bad" not in raw.components
