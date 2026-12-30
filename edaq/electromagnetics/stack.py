"""Library-independent physical stack and package descriptions in SI units."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class EMDielectric:
    """A rectangular material domain in assembly coordinates, in metres."""

    name: str
    bounds_m: tuple[float, float, float, float, float, float]
    relative_permittivity: float
    loss_tangent: float = 0.0

    def __post_init__(self):
        b = self.bounds_m
        if (
            not self.name
            or len(b) != 6
            or not all(math.isfinite(x) for x in b)
            or any(b[i] >= b[i + 3] for i in range(3))
            or not math.isfinite(self.relative_permittivity)
            or self.relative_permittivity <= 0
            or not math.isfinite(self.loss_tangent)
            or self.loss_tangent < 0
        ):
            raise ValueError("Dielectric needs a name, ordered 3D bounds and valid material data")


@dataclass(frozen=True)
class EMMetalLayer:
    """Map the masks of one die to a physical sheet in assembly coordinates.

    Mask coordinates use chip-local metres. Ports, grounds and package links
    use assembly coordinates. Conductivity is the bulk value for finite-metal
    studies. Kinetic inductance is in henries per square.
    """

    chip: str
    layers: tuple[str, ...]
    z_m: float
    etch_layers: tuple[str, ...] = ()
    ground_plane: bool = False
    origin_m: tuple[float, float] = (0.0, 0.0)
    thickness_m: float = 100e-9
    conductivity_s_m: float = 5.8e7
    kinetic_inductance_h_sq: float = 0.0
    perfect_conductor: bool = False
    ground_outline_layer: str | None = None

    def __post_init__(self):
        labels = (*self.layers, *self.etch_layers)
        if (
            not self.chip
            or (
                self.ground_outline_layer is not None
                and (not self.ground_plane or self.ground_outline_layer in labels)
            )
            or not labels
            or any(not isinstance(s, str) or not s for s in labels)
            or len(set(labels)) != len(labels)
            or len(self.origin_m) != 2
            or not all(math.isfinite(v) for v in (self.z_m, *self.origin_m))
            or not math.isfinite(self.thickness_m)
            or self.thickness_m <= 0
            or not math.isfinite(self.conductivity_s_m)
            or self.conductivity_s_m < 0
            or (self.conductivity_s_m == self.kinetic_inductance_h_sq == 0)
            != self.perfect_conductor
            or not math.isfinite(self.kinetic_inductance_h_sq)
            or self.kinetic_inductance_h_sq < 0
        ):
            raise ValueError("Invalid metal plane mask binding, placement or thin-film material")


@dataclass(frozen=True)
class EMLink:
    """A conducting package connection, including both landing points in 3D.

    A wirebond uses a round section of the specified diameter. An airbridge
    uses a rectangular horizontal span and two vertical rectangular risers.
    """

    name: str
    kind: Literal["wirebond", "airbridge"]
    points_m: tuple[tuple[float, float, float], ...]
    width_m: float
    thickness_m: float
    conductivity_s_m: float = 5.8e7

    def __post_init__(self):
        pts = self.points_m
        if (
            not self.name
            or self.kind not in {"wirebond", "airbridge"}
            or len(pts) < 2
            or any(len(p) != 3 or not all(math.isfinite(v) for v in p) for p in pts)
            or any(math.dist(p, q) <= 0 for p, q in zip(pts[:-1], pts[1:], strict=True))
            or not all(
                math.isfinite(v) and v > 0
                for v in (self.width_m, self.thickness_m, self.conductivity_s_m)
            )
        ):
            raise ValueError("Invalid package link centreline, section or conductivity")
        if self.kind == "airbridge" and (
            len(pts) != 4
            or tuple(pts[0][:2]) != tuple(pts[1][:2])
            or tuple(pts[2][:2]) != tuple(pts[3][:2])
            or pts[1][2] != pts[2][2]
        ):
            raise ValueError("An airbridge requires two vertical risers and a horizontal span")


@dataclass(frozen=True)
class EMStack:
    """Dielectric volumes, physical mask planes and package interconnects."""

    dielectrics: tuple[EMDielectric, ...]
    metals: tuple[EMMetalLayer, ...]
    links: tuple[EMLink, ...] = ()

    def __post_init__(self):
        if not self.metals:
            raise ValueError("Specify at least one metal plane")
        if (
            any(not isinstance(m, EMMetalLayer) for m in self.metals)
            or any(not isinstance(d, EMDielectric) for d in self.dielectrics)
            or any(not isinstance(v, EMLink) for v in self.links)
        ):
            raise TypeError("Use physical stack objects for materials, mask planes and links")
        for names in ([b.name for b in self.dielectrics], [v.name for v in self.links]):
            if len(names) != len(set(names)):
                raise ValueError("Duplicate package link or material volume name")
        for i, body in enumerate(self.dielectrics):
            a = body.bounds_m
            for other in self.dielectrics[:i]:
                b = other.bounds_m
                if all(min(a[k + 3], b[k + 3]) - max(a[k], b[k]) > 1e-15 for k in range(3)):
                    raise ValueError(
                        f"Overlapping dielectric volumes {body.name!r}, {other.name!r}"
                    )
        bindings = [(m.chip, layer) for m in self.metals for layer in (*m.layers, *m.etch_layers)]
        if len(bindings) != len(set(bindings)):
            raise ValueError("A mask on a die must map to exactly one physical plane")

    @classmethod
    def from_process(cls, design, evidence) -> EMStack:
        """Build the stack from revisioned ProcessEvidence using PDK mask and material names.

        Supply z_m for each layer in a multilayer or multidie assembly. For
        single-face dies the substrate top defaults to zero. Dielectric z_m
        is its bottom. Optional origin_m shifts the die footprint and masks.
        """
        dielectrics, metals = [], []
        for i, row in enumerate(evidence.stackup):
            if not {"chip", "material", "semantic_layer", "thickness_m"} <= row.keys():
                raise ValueError(f"Incomplete process stackup row {i}")
            if row["material"] not in evidence.materials:
                raise ValueError(f"Missing process material {row['material']!r}")
            chip = row["chip"]
            material = evidence.materials[row["material"]]
            semantic = row["semantic_layer"]
            thickness = row["thickness_m"]
            if (
                not isinstance(thickness, (int, float))
                or not math.isfinite(thickness)
                or thickness <= 0
            ):
                raise ValueError(f"Invalid thickness in stackup row {i}")
            origin = tuple(row.get("origin_m", (0.0, 0.0)))
            if len(origin) != 2 or chip not in design.chips:
                raise ValueError(f"Invalid stackup row {i}: chip or placement")
            same_kind = [
                r
                for r in evidence.stackup
                if r.get("chip") == chip and (r.get("semantic_layer") is None) == (semantic is None)
            ]
            if "z_m" not in row and (
                len(same_kind) > 1 or len({r.get("chip") for r in evidence.stackup}) > 1
            ):
                raise ValueError(f"Specify physical z_m for stackup row {i} on {chip!r}")
            if material.get("kind") == "dielectric" and semantic is None:
                if not {"relative_permittivity", "loss_tangent"} <= material.keys():
                    raise ValueError(f"Missing dielectric material parameters in row {i}")
                w, h = design.chips[chip]["size"]
                x, y = origin
                z = row.get("z_m", -thickness)
                dielectrics.append(
                    EMDielectric(
                        f"{chip}.{i}.{row['material']}",
                        (x - w / 2, y - h / 2, z, x + w / 2, y + h / 2, z + thickness),
                        material["relative_permittivity"],
                        material["loss_tangent"],
                    )
                )
            elif (
                material.get("kind") in {"conductor", "superconductor", "pec"}
                and semantic is not None
            ):
                lk = material.get("kinetic_inductance_h_sq", 0.0)
                depth = material.get("london_depth_m")
                if depth is not None and (not math.isfinite(depth) or depth <= 0):
                    raise ValueError("London depth must be finite and positive")
                if depth is not None and "kinetic_inductance_h_sq" not in material:
                    lk = 4e-7 * math.pi * depth / math.tanh(thickness / depth)
                mask = (
                    design.pdk.technology.layers.get(semantic) if design.pdk is not None else None
                )
                metals.append(
                    EMMetalLayer(
                        chip,
                        (semantic, *row.get("additional_layers", ())),
                        row.get("z_m", 0.0),
                        tuple(row.get("etch_layers", ())),
                        row.get("ground_plane", mask is not None and mask.polarity == "negative"),
                        origin,
                        thickness,
                        material.get("conductivity_S_m", 0.0),
                        lk,
                        material["kind"] == "pec",
                        row.get("ground_outline_layer"),
                    )
                )
            else:
                raise ValueError(f"Unsupported physical binding for stackup row {i}")
        links = tuple(EMLink(**link) for link in evidence.bonding.get("links", ()))
        return cls(tuple(dielectrics), tuple(metals), links)
