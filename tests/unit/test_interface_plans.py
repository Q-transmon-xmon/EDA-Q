"""Explicit capability and physical connection-plan contracts."""

import pytest

from edaq.core import Design
from edaq.core.connectivity import Endpoint
from edaq.devices.metal_component import import_metal_component
from edaq.interfaces import (
    ConnectionPlan,
    DeviceProfileRegistry,
    PortBinding,
    Terminal,
)
from edaq.pdk.metal import MetalProvider
from edaq.pdk.metal._dependency import require_quantum_metal
from edaq.pdk.providers import ReferenceTestProvider


@pytest.fixture
def metal_provider():
    try:
        require_quantum_metal()
    except ImportError as exc:
        pytest.skip(str(exc))
    return MetalProvider()


def test_profile_does_not_infer_functional_coupling_from_native_pin_names(metal_provider):
    provider = metal_provider
    profile = provider.profile("metal.lumped.CapNInterdigital")
    assert profile.kind == "other"
    assert profile.supports("electrical", "electrical") is True
    assert profile.internal_links[0]["mechanism"] == "capacitive"
    assert profile.metadata["internal_relation"].startswith("two electrical")
    registry = DeviceProfileRegistry([profile])
    with pytest.raises(ValueError, match="no coupling/capacitive capability"):
        registry.require(profile.model, "coupling", "capacitive")


def test_profile_registry_and_connection_plan_validate_real_terminals(metal_provider):
    provider = metal_provider
    native = provider.catalog.create("metal.terminations.LaunchpadWirebond", pos_x=-1.5)
    other = provider.catalog.create(
        "metal.terminations.LaunchpadWirebond", pos_x=1.5, orientation=180
    )
    design = Design("plan", pdk=provider)
    import_metal_component(
        design, native, name="left", terminal_bindings={"tie": {"role": "drive"}}
    )
    import_metal_component(
        design, other, name="right", terminal_bindings={"tie": {"role": "drive"}}
    )
    plan = ConnectionPlan(
        "drive",
        PortBinding(Endpoint("left", "tie"), "drive", "electrical"),
        PortBinding(Endpoint("right", "tie"), "drive", "electrical"),
        route_model="metal.tlines.RouteStraight",
        mechanism="electrical",
    )
    assert plan.validate(design, require_opposite_normals=True) == []
    bad = ConnectionPlan(
        "bad",
        PortBinding(Endpoint("left", "tie"), "drive", "electrical"),
        PortBinding(Endpoint("right", "tie"), "drive", "electrical"),
        route_model="metal.tlines.RouteStraight",
        mechanism="electrical",
    )
    assert bad.validate(design) == []
    errors = ConnectionPlan(
        "wrong",
        PortBinding(Endpoint("left", "tie"), "coupling", "capacitive"),
        PortBinding(Endpoint("right", "tie"), "coupling", "capacitive"),
        route_model="metal.lumped.CapNInterdigital",
        mechanism="capacitive",
    ).validate(design)
    assert any("expected capacitive" in error for error in errors)


def test_plan_rejects_cross_chip_electrical_connection():
    provider = ReferenceTestProvider()
    design = Design("chips", pdk=provider)
    design.add_chip("carrier", (1e-2, 1e-2))
    left = Terminal("left", "a", (0.0, 0.0), 0.0, chip="main", interface="electrical", role="drive")
    right = Terminal(
        "right", "b", (1.0, 0.0), 180.0, chip="carrier", interface="electrical", role="drive"
    )

    class Holder:
        def __init__(self, terminal):
            self.name = terminal.component
            self.terminals = {terminal.name: terminal}

        def get_terminal(self, name):
            return self.terminals[name]

    design._components[0] = Holder(left)
    design._name_to_id["left"] = 0
    design._components[1] = Holder(right)
    design._name_to_id["right"] = 1
    plan = ConnectionPlan(
        "cross",
        PortBinding(Endpoint("left", "a"), "drive", "electrical"),
        PortBinding(Endpoint("right", "b"), "drive", "electrical"),
        route_model="cpw",
        mechanism="electrical",
    )
    assert any("crosses chips" in error for error in plan.validate(design))
