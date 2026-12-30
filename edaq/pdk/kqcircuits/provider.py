"""KQC face/layer semantics with a replaceable, unqualified default process."""

import copy
from dataclasses import asdict

from edaq.pdk.technology import CPWProfile, MaskLayer, ProcessRules, Technology

from .catalog import KQCatalog


class KQProvider:
    """Native KQCircuits library plus all upstream face layers; no fitted process."""

    primitives: frozenset[str] = frozenset()

    def __init__(self, path="", *, technology=None):
        self.catalog = KQCatalog(path)
        self.catalog.component_class("kqc.elements.Launcher")
        from kqcircuits.defaults import default_faces

        self.face_layers = {
            face: {key: value for key, value in layers.items() if hasattr(value, "layer")}
            for face, layers in default_faces.items()
        }
        masks = {
            f"{face}_{key}": MaskLayer(
                value.layer,
                value.datatype,
                "negative" if key in {"base_metal_gap", "base_metal_gap_wo_grid"} else "positive",
            )
            for face, layers in self.face_layers.items()
            for key, value in layers.items()
            if key != "ports"
        }
        primary = masks.pop("1t1_base_metal_gap_wo_grid")
        masks["base_metal"] = primary
        self.technology = technology or Technology(
            name="KQCircuits_Defaults",
            status="unqualified_defaults",
            rules=ProcessRules(1e-6, 1e-6),
            cpw={
                role: CPWProfile(10e-6, 6e-6, 100e-6)
                for role in ("drive", "resonator", "feedline", "qubit_flux", "coupler_flux")
            },
            layers=masks,
            supported_models=frozenset(self.catalog.elements),
        )
        self._manifest = self.catalog.manifest()

    def provenance(self):
        """Return source hashes, layer mapping and explicit missing process evidence."""
        return {
            "provider": type(self).__name__,
            "component_source": "KQCircuits",
            "root": str(self.catalog.root),
            "resources_sha256": self._manifest["resources_sha256"],
            "missing_required_resources": self._manifest["missing_required_resources"],
            "process_assumptions": {
                "technology": self.technology.name,
                "status": self.technology.status,
                "rules": asdict(self.technology.rules),
                "stackup": None,
                "bonding": None,
                "junction_calibration": None,
                "fabrication_pdk": False,
            },
        }

    def profile(self, identifier, *, options=None):
        """Delegate structural capabilities to the native catalog."""
        return self.catalog.profile(identifier, options=options)

    def component_options(self, identifier, *, role=None, options=None):
        """Apply PDK a/b/r only where declared; caller overrides remain explicit."""
        self.technology.require_model(identifier)
        result = copy.deepcopy(options or {})
        if role:
            cpw = self.technology.profile(role)
            schema = self.catalog.parameters(identifier)
            for key, value in {"a": cpw.width, "b": cpw.gap, "r": cpw.radius}.items():
                if key in schema:
                    result.setdefault(key, value * 1e6)
        return result

    def capacitor_islands(self, *args):
        raise NotImplementedError(
            "Select a native KQCircuits capacitor/qubit; no QFoundry primitive"
        )

    def junction(self, *args):
        raise NotImplementedError(
            "Select a native KQC junction and supply its process qualification"
        )
