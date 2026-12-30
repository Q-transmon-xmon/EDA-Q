"""QPDK native layers, cross-sections, stack and versioned process resources."""

import copy
import hashlib
import os
from importlib import import_module
from importlib.metadata import version
from pathlib import Path

from edaq.interfaces.analysis import content_revision
from edaq.pdk.technology import CPWProfile, MaskLayer, ProcessRules, Technology

from .catalog import QPDKCatalog, _activate


class QPDKProvider:
    """Generic superconducting process and public quantum-rf-pdk cell catalog."""

    primitives: frozenset[str] = frozenset()

    def __init__(self, path=""):
        self.catalog = QPDKCatalog(path or os.environ.get("EDAQ_QPDK_SOURCE", ""))
        self.root = self.catalog.root
        native = import_module("qpdk")
        tech = native.tech
        self.layer_map = {
            name: (layer.layer, layer.datatype) for name, layer in native.LAYER.__members__.items()
        }
        self.helper_layers = frozenset(
            name
            for name, layer in native.LAYER.__members__.items()
            if layer not in tech.NON_METADATA_LAYERS
        )
        self.process_files = {
            name: self.root / relative
            for name, relative in {
                "layer_views": "layers.yaml",
                "klayout_layers": "klayout/layers.lyp",
                "klayout_technology": "klayout/tech.lyt",
            }.items()
        }
        self.layer_stack = copy.deepcopy(native.LAYER_STACK)
        self.layer_stack_3d = copy.deepcopy(native.LAYER_STACK_3D)
        self.material_properties = copy.deepcopy(tech.material_properties)
        self.layer_connectivity = tuple(tuple(rule) for rule in tech.LAYER_CONNECTIVITY)
        with _activate(native.PDK):
            route = self.catalog.cross_section("cpw")
            cpw = CPWProfile(
                route.width * 1e-6, tech.get_etch_section(route).width * 1e-6, route.radius * 1e-6
            )
        masks = {
            ("base_metal" if name == "M1_DRAW" else name): MaskLayer(
                *pair, polarity="negative" if name.endswith("_ETCH") else "positive"
            )
            for name, pair in self.layer_map.items()
        }
        self.technology = Technology(
            "quantum-rf-pdk",
            ProcessRules(min_width=2e-6, min_space=2e-6, grid=native.PDK.dbu * 1e-6),
            {
                role: cpw
                for role in (
                    "coupling",
                    "drive",
                    "feedline",
                    "resonator",
                    "qubit_flux",
                    "coupler_flux",
                )
            },
            masks,
            supported_models=frozenset(self.catalog.elements),
            status="generic_process",
        )
        versions = {p: version(p) for p in ("qpdk", "gdsfactory", "kfactory", "klayout")}
        adapter = Path(__file__).parent
        inputs = [
            *adapter.glob("*.py"),
            *adapter.glob("*.drc"),
            adapter.parents[1] / "devices/qpdk_component.py",
        ]
        implementation = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(inputs)
        }
        self._provenance = {
            "provider": "quantum-rf-pdk",
            "root": str(self.root),
            "resources_sha256": self.catalog.manifest()["resources_sha256"],
            "versions": versions,
            "source_project_sha256": content_revision([versions, implementation]),
            "process_assumptions": {
                "fabrication_pdk": False,
                "drc_scope": "edaq_local_geometry",
                "upstream_drc": "GDSFactory+ hosted QPDK project",
            },
        }

    def process_evidence(self, design):
        """Resolve the native single-die M1 process and silicon substrate in SI."""
        from edaq.pdk.qualification import ProcessEvidence

        rows = design.geometry.polygons
        physical = rows[~rows.helper.astype(bool)]
        chips = set(physical.chip)
        if len(chips) != 1 or set(physical.layer) - {"base_metal", "M1_ETCH"}:
            raise ValueError("Supply assembly ProcessEvidence for a multidie or non-M1 QPDK device")
        chip = next(iter(chips))
        bounded_ground = bool(((rows.chip == chip) & (rows.layer == "SIM_AREA")).any())
        levels = self.layer_stack.layers
        source = str(self.root / "tech.py")
        silicon = self.material_properties[levels["Substrate"].material]
        return ProcessEvidence(
            source=source,
            materials={
                "substrate": {
                    "kind": "dielectric",
                    "source": source,
                    "relative_permittivity": silicon["relative_permittivity"],
                    "loss_tangent": silicon["loss_tangent"],
                },
                "M1": {"kind": "pec", "source": source},
            },
            stackup=(
                {
                    "chip": chip,
                    "material": "substrate",
                    "semantic_layer": None,
                    "thickness_m": levels["Substrate"].thickness * 1e-6,
                    "z_m": levels["Substrate"].zmin * 1e-6,
                },
                {
                    "chip": chip,
                    "material": "M1",
                    "semantic_layer": "base_metal",
                    "additional_layers": ("M1_ETCH",),
                    "ground_plane": bounded_ground,
                    "ground_outline_layer": "SIM_AREA" if bounded_ground else None,
                    "thickness_m": levels["M1"].thickness * 1e-6,
                    "z_m": levels["M1"].zmin * 1e-6,
                },
            ),
        )

    def provenance(self) -> dict:
        """Return dependency versions and immutable content fingerprint inputs."""
        return copy.deepcopy(self._provenance)
