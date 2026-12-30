"""Metal component source plus an explicitly unqualified default process deck."""

import copy
from dataclasses import asdict

from edaq.pdk.technology import CPWProfile, MaskLayer, ProcessRules, Technology

from .catalog import MetalCatalog


class MetalProvider:
    primitives: frozenset[str] = frozenset()

    def __init__(self, path="", *, technology=None):
        self.catalog = MetalCatalog(path)
        self._default_process = technology is None
        self._manifest = self.catalog.manifest()
        self.technology = technology or Technology(
            name="Metal_Defaults",
            status="unqualified_defaults",
            rules=ProcessRules(min_width=1e-6, min_space=1e-6),
            cpw={
                role: CPWProfile(10e-6, 6e-6, 50e-6)
                for role in ("drive", "resonator", "feedline", "qubit_flux", "coupler_flux")
            },
            layers={"base_metal": MaskLayer(1, polarity="negative")},
            supported_models=frozenset(self.catalog.elements),
        )

    def provenance(self):
        return {
            "provider": type(self).__name__,
            "component_source": "Qiskit/Quantum Metal",
            "root": str(self.catalog.root),
            "sha256": self._manifest["resources_sha256"],
            "source_project_sha256": self._manifest["source_project_sha256"],
            "process_assumptions": {
                "uses_default_deck": self._default_process,
                "technology": self.technology.name,
                "status": self.technology.status,
                "rules": asdict(self.technology.rules),
                "cpw": {k: asdict(v) for k, v in self.technology.cpw.items()},
                "effective_permittivity": {
                    "value": self.technology.effective_permittivity,
                    "calibration": "unspecified",
                },
                "stackup": None,
                "junction_fabrication": None,
                "fabrication_pdk": False,
            },
        }

    def profile(self, identifier, *, options=None):
        """Return structural native capability data; functional bindings remain explicit."""
        return self.catalog.profile(identifier, options=options)

    def component_options(self, identifier, *, role=None, options=None):
        """Apply a PDK CPW profile only to declared native width/gap fields.

        Explicit overrides are preserved and checked at route endpoints. Dynamic
        connection pads receive defaults only for keys in their native schema.
        ReadoutResFC defaults to cutting the CPW gap on its trace layer across
        Metal versions. An explicit cut layer is preserved.
        """
        self.technology.require_model(identifier)
        result = copy.deepcopy(options or {})
        if identifier == "metal.resonators.ReadoutResFC":
            trace_layer = result.get("layer", self.catalog.parameters(identifier)["layer"])
            result.setdefault("layer_subtract", trace_layer)
        if role is None:
            return result
        cpw = self.technology.profile(role)
        template = self.catalog.parameters(identifier)
        values = {
            "trace_width": cpw.width,
            "trace_gap": cpw.gap,
            "cpw_width": cpw.width,
            "cpw_gap": cpw.gap,
            "claw_cpw_width": cpw.width,
            "frame_cpw_width": cpw.width,
            "finger_cpw_width": cpw.width,
            "prime_width": cpw.width,
            "prime_gap": cpw.gap,
            "second_width": cpw.width,
            "second_gap": cpw.gap,
            "readout_cpw_width": cpw.width,
            "readout_cpw_gap": cpw.gap,
        }
        if identifier.endswith((".OpenToGround", ".ShortToGround")):
            values.update(width=cpw.width, gap=cpw.gap)
        for key, value in values.items():
            if key in template:
                result.setdefault(key, f"{value}m")
        pad_template = template.get("_default_connection_pads", {})
        for pad in result.get("connection_pads", {}).values():
            for key, value in values.items():
                if key in pad_template:
                    pad.setdefault(key, f"{value}m")
        return result

    def capacitor_islands(self, *args):
        raise NotImplementedError(
            "Select a native Metal device; Metal supplies no QFoundry island primitive"
        )

    def junction(self, *args):
        raise NotImplementedError(
            "Metal junction sheets need an explicit fabrication-junction adapter"
        )
