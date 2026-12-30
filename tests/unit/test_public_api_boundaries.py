"""Base APIs remain usable without native PDKs or external solvers."""

import subprocess
import sys
from dataclasses import replace

import pytest

from edaq.layout import RoutingPolicy
from edaq.pdk.technology import CPWProfile, MaskLayer, ProcessRules, Technology


def test_base_public_modules_import_without_optional_native_dependencies():
    code = """
import importlib.abc
import sys

class BlockNativeDependencies(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'klayout', 'kqcircuits', 'qiskit_metal', 'pyaedt'}:
            raise ModuleNotFoundError(fullname)

sys.meta_path.insert(0, BlockNativeDependencies())
from edaq.core import Design
from edaq.topology import generate_topology
from edaq.layout import RoutingPolicy, build_layout, place_topology
from edaq.devices import ComponentLibrary
from edaq.equivalent_circuit import calculate_equivalent_circuit
from edaq.electromagnetics import simulate_electromagnetics
assert len(generate_topology('grid', rows=2, columns=2).nodes) == 4
assert RoutingPolicy().package_layout == 'four_sides'
assert Design().components == {}
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0, 0.0])
def test_invalid_process_and_route_dimensions_fail_at_configuration(value):
    with pytest.raises(ValueError, match="finite and positive"):
        CPWProfile(value, 6e-6, 50e-6)
    with pytest.raises(ValueError, match="finite and positive"):
        ProcessRules(min_space=value)
    with pytest.raises(ValueError, match="finite and positive"):
        RoutingPolicy(lane_pitch=value)


@pytest.mark.parametrize("value", [-1, 65536, 1.2, True])
def test_invalid_mask_identifiers_are_rejected(value):
    with pytest.raises(ValueError, match="integer from 0 to 65535"):
        MaskLayer(value)
    with pytest.raises(ValueError, match="integer from 0 to 65535"):
        MaskLayer(1, datatype=value)


def test_nonfinite_effective_permittivity_is_rejected():
    technology = Technology("example", ProcessRules(), {}, {"base_metal": MaskLayer(1)})
    with pytest.raises(ValueError, match="finite and positive"):
        replace(technology, effective_permittivity=float("nan"))
