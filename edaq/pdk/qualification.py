"""Explicit fabrication evidence shared by component sources and process decks."""

import math
from dataclasses import asdict, dataclass, field

from edaq.interfaces.analysis import AnalysisContext, content_revision


@dataclass(frozen=True)
class ProcessEvidence:
    """References to externally supplied, revisioned fabrication data."""

    stackup: tuple[dict, ...] = ()
    materials: dict = field(default_factory=dict)
    junction: dict = field(default_factory=dict)
    bonding: dict = field(default_factory=dict)
    ground_return: dict = field(default_factory=dict)
    source: str | None = None
    excluded_masks: tuple[dict, ...] = ()

    def __post_init__(self):
        if not all(isinstance(v, dict) for v in self.stackup):
            raise TypeError("Process stackup must contain layer dictionaries")
        if not all(
            isinstance(v, dict)
            for v in (self.materials, self.junction, self.bonding, self.ground_return)
        ):
            raise TypeError("Process models must be dictionaries")
        if not all(isinstance(v, dict) for v in self.materials.values()):
            raise TypeError("Each material must declare a physical model dictionary")
        for mask in self.excluded_masks:
            if not isinstance(mask, dict) or not all(
                mask.get(k) for k in ("chip", "layer", "reason")
            ):
                raise ValueError("An excluded EM mask needs its chip, layer and physical reason")

    @property
    def revision(self):
        return content_revision(asdict(self))


def qualify_process(design, evidence=None, *, geometry_passed=False):
    evidence = evidence or ProcessEvidence()
    technology = design.pdk.technology
    missing = []
    for name in ("stackup", "materials", "junction", "bonding", "ground_return", "source"):
        if not getattr(evidence, name):
            missing.append(name)

    def positive(value):
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value > 0
        )

    coverage = set()
    substrate_coverage = set()
    for layer in evidence.stackup:
        if not {"chip", "material", "thickness_m", "semantic_layer"} <= layer.keys():
            missing.append("stackup layer fields")
        elif (
            not positive(layer["thickness_m"])
            or (
                layer["semantic_layer"] is not None
                and layer["semantic_layer"] not in technology.layers
            )
            or layer["chip"] not in design.chips
        ):
            missing.append("valid stackup thickness/layer")
        else:
            coverage.add((layer["chip"], layer["semantic_layer"]))
            if (
                layer["semantic_layer"] is None
                and evidence.materials.get(layer["material"], {}).get("kind") == "dielectric"
            ):
                substrate_coverage.add(layer["chip"])
        if layer.get("material") not in evidence.materials:
            missing.append("stackup material definitions")
    if not {(chip, "base_metal") for chip in design.chips} <= coverage:
        missing.append("stackup coverage for all dies")
    if set(design.chips) != substrate_coverage:
        missing.append("substrate stackup for all dies")
    for name, material in evidence.materials.items():
        if not isinstance(material, dict) or not material.get("source"):
            missing.append(f"material {name}: source")
            continue
        if material.get("kind") == "dielectric":
            if not positive(material.get("relative_permittivity")):
                missing.append(f"material {name}: relative_permittivity")
            loss = material.get("loss_tangent")
            if not isinstance(loss, (int, float)) or not math.isfinite(loss) or loss < 0:
                missing.append(f"material {name}: loss_tangent")
        if material.get("kind") not in {"dielectric", "conductor", "superconductor"}:
            missing.append(f"material {name}: kind")
        if material.get("kind") in {"conductor", "superconductor"} and not (
            positive(material.get("conductivity_S_m"))
            or positive(material.get("london_depth_m"))
            or positive(material.get("kinetic_inductance_h_sq"))
        ):
            missing.append(f"material {name}: conductor model")
    for name, model, fields in (
        ("junction", evidence.junction, ("critical_current_A", "capacitance_F")),
        ("bonding", evidence.bonding, ("die_gap_m", "alignment_tolerance_m")),
    ):
        if (
            not model.get("source")
            or not model.get("model")
            or any(not positive(model.get(f)) for f in fields)
        ):
            missing.append(f"{name}: revisioned physical model")
    if not all(
        evidence.ground_return.get(k)
        for k in ("source", "model", "layout_revision", "validation_reference")
    ):
        missing.append("ground_return: layout and validation evidence")
    elif evidence.ground_return["layout_revision"] != AnalysisContext.for_layout(design).revision:
        missing.append("ground_return: evidence belongs to another layout revision")
    if technology.status in {
        "unqualified_defaults",
        "contract_test_only",
        "unqualified",
        "engineering_starting_values",
    }:
        missing.append("qualified process deck")
    reservations = design.metadata.get("ground_contact_plan")
    if reservations and not reservations.get("physical_contacts_created"):
        missing.append("physical bonding geometry for ground reservations")
    return {
        "technology": technology.name,
        "technology_status": technology.status,
        "process_revision": evidence.revision,
        "status": "engineering_review" if geometry_passed and not missing else "unqualified",
        "geometry_passed": bool(geometry_passed),
        "missing_evidence": sorted(set(missing)),
        "evidence": asdict(evidence),
        "fabrication_released": False,
    }
