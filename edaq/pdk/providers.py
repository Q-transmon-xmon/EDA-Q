"""QFoundry adapter and a separate, explicitly non-foundry test process."""

from __future__ import annotations

from dataclasses import replace

from .technology import CPWProfile, MaskLayer, ProcessRules, Technology

MODELS = frozenset({"qfoundry.squid", "qfoundry.fixed_qubit", "floating_bridge", "squid_bridge"})


class QFoundryProvider:
    primitives = frozenset({"capacitor_islands", "junction"})

    def __init__(self, path=""):
        from .qfoundry import cpw_parameters, pdk_root

        self.root = pdk_root(path)
        from .catalog import QFoundryCatalog

        self.catalog = QFoundryCatalog(self.root)
        # Snapshot all source and process resources used by this provider instance.
        self._source_hashes = self.catalog.manifest()["resources_sha256"]
        profiles = cpw_parameters(str(self.root))
        self.technology = Technology(
            "QFoundry",
            ProcessRules(),
            {
                role: CPWProfile(**{k: v * 1e-6 for k, v in profiles[key].items()})
                for role, key in {
                    "drive": "feedline",
                    "feedline": "feedline",
                    "resonator": "resonator",
                    "qubit_flux": "flux_line",
                    "coupler_flux": "flux_line",
                }.items()
            },
            {
                "base_metal": MaskLayer(1, polarity="negative"),
                "junction": MaskLayer(2),
                "patch": MaskLayer(4),
            },
            supported_models=MODELS
            | frozenset(
                identifier
                for identifier, element in self.catalog.elements.items()
                if element.kind != "external"
            ),
            bonding_layers={
                "quantum": {"ubm": MaskLayer(148, 1), "bump": MaskLayer(149, 1)},
                "carrier": {"ubm": MaskLayer(20, 2), "bump": MaskLayer(21, 2)},
            },
        )

    def capacitor_islands(self, width_um, height_um, gap_um):
        from .qfoundry import capacitor_islands

        return capacitor_islands(width_um, height_um, gap_um, str(self.root))

    def junction(self, width_um, gap_um):
        from .qfoundry import junction_template

        width_um = round(width_um, 9)
        if not 0.2 <= width_um <= 0.3:
            raise ValueError("QFoundry junction width must be in [0.2, 0.3] um")
        return junction_template(round(width_um, 9), str(self.root), gap_um)

    def provenance(self):
        return {
            "provider": type(self).__name__,
            "root": str(self.root),
            "sha256": {str(self.root / p): digest for p, digest in self._source_hashes.items()},
        }


class ReferenceTestProvider:
    """An independent analytic process for contract tests, never a fabrication PDK.

    Its different capacitor, line widths, gaps and layer numbers make accidental
    QFoundry dependencies observable. It has no Josephson junction capability.
    """

    primitives = frozenset({"capacitor_islands"})

    def __init__(self):
        self.technology = Technology(
            "analytic_contract_test",
            ProcessRules(min_width=4e-6, min_space=8e-6, capacitive_gap=18e-6),
            {
                role: CPWProfile(20e-6, 10e-6, 25e-6 if role == "resonator" else 60e-6)
                for role in ("drive", "feedline", "resonator", "qubit_flux", "coupler_flux")
            },
            {"base_metal": MaskLayer(31, 2, "negative")},
            supported_models=frozenset({"test.island", "floating_bridge"}),
            effective_permittivity=5.5,
            status="contract_test_only",
        )

    def capacitor_islands(self, width_um, height_um, gap_um):
        from .qfoundry import box

        return (
            box(-width_um / 2, gap_um / 2, width_um / 2, gap_um / 2 + height_um),
            box(-width_um / 2, -gap_um / 2 - height_um, width_um / 2, -gap_um / 2),
        )

    def junction(self, width_um, gap_um):
        raise ValueError("The analytic contract-test process has no junction primitive")

    def provenance(self):
        return {"provider": type(self).__name__, "version": 1, "fabrication_pdk": False}


def with_technology(provider, **overrides):
    """Derive a rule deck while retaining the explicitly selected primitive provider."""
    import copy

    result = copy.copy(provider)
    result.technology = replace(provider.technology, **overrides)
    return result
