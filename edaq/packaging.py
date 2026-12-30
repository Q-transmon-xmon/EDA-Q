"""Optional registered ground-bump planning, separate from circuit connectivity."""

import math
from dataclasses import asdict, dataclass

import klayout.db as kdb

from edaq.pdk.qfoundry import DBU


@dataclass(frozen=True)
class GroundBumpPolicy:
    pitch_um: float = 500
    refinement_pitch_um: float = 250
    diameter_um: float = 30
    ubm_um: float = 50
    clearance_um: float = 80
    minimum_per_region: int = 2

    def __post_init__(self):
        if (
            min(
                self.pitch_um,
                self.refinement_pitch_um,
                self.diameter_um,
                self.ubm_um,
                self.clearance_um,
                self.minimum_per_region,
            )
            <= 0
        ):
            raise ValueError("Ground-bump dimensions and coverage must be positive")
        if self.ubm_um < self.diameter_um:
            raise ValueError("UBM must enclose bump")


def disk(x, y, diameter):
    return kdb.Region(
        kdb.DPolygon(
            [
                kdb.DPoint(
                    x + diameter / 2 * math.cos(i * math.tau / 64),
                    y + diameter / 2 * math.sin(i * math.tau / 64),
                )
                for i in range(64)
            ]
        ).to_itype(DBU)
    )


def grounds(masks):
    common = kdb.Region(max(masks["carrier"]["metal"].each(), key=lambda p: p.area()))
    return masks["quantum"]["ground"], common


def plan_ground_bumps(design, policy):
    from edaq.verification import resolved_masks

    mappings = design.pdk.technology.bonding_layers
    if any(
        chip not in mappings or not {"ubm", "bump"} <= mappings[chip].keys()
        for chip in ("quantum", "carrier")
    ):
        raise ValueError("Selected PDK has no two-die UBM/bump layer mapping")
    qground, cground = grounds(resolved_masks(design))
    allowed = (qground & cground).sized(-round(policy.clearance_um / DBU))
    extent = min(design.chips["quantum"]["size"]) * 5e5
    centers = []

    def append(x, y):
        if (x, y) not in centers and (disk(x, y, policy.ubm_um) - allowed).is_empty():
            centers.append((x, y))

    count = int((extent - policy.pitch_um) / policy.pitch_um)
    for ix in range(-count, count + 1):
        for iy in range(-count, count + 1):
            append(ix * policy.pitch_um, iy * policy.pitch_um)
    for polygon in qground.each():
        region = kdb.Region(polygon)

        def covered(region=region):
            return sum(not (disk(x, y, policy.ubm_um) & region).is_empty() for x, y in centers)

        if covered() >= policy.minimum_per_region:
            continue
        step, bbox = policy.refinement_pitch_um, region.bbox()
        count = int((extent - step) / step)
        candidates = []
        for ix in range(
            max(-count, math.floor(bbox.left * DBU / step) - 1),
            min(count, math.ceil(bbox.right * DBU / step) + 1) + 1,
        ):
            for iy in range(
                max(-count, math.floor(bbox.bottom * DBU / step) - 1),
                min(count, math.ceil(bbox.top * DBU / step) + 1) + 1,
            ):
                x, y = ix * step, iy * step
                pad = disk(x, y, policy.ubm_um)
                if (pad - allowed).is_empty() and not (pad & region).is_empty():
                    candidates.append((x, y))
        cx, cy = bbox.center().x * DBU, bbox.center().y * DBU
        candidates.sort(key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
        for x, y in candidates:
            append(x, y)
            if covered() >= policy.minimum_per_region:
                break
    design.metadata["ground_bump_policy"] = asdict(policy)
    design.metadata["ground_bumps_um"] = centers


def check_ground_bumps(design, masks):
    policy = GroundBumpPolicy(**design.metadata["ground_bump_policy"])
    qground, cground = grounds(masks)
    bumps, bad = kdb.Region(), []
    for x, y in design.metadata["ground_bumps_um"]:
        guard = disk(x, y, policy.ubm_um).sized(round(policy.clearance_um / DBU))
        if not (guard - qground).is_empty() or not (guard - cground).is_empty():
            bad.append([x, y])
        bumps += disk(x, y, policy.diameter_um)
    coverage = [(kdb.Region(p) & bumps).merged().count() for p in qground.each()]
    return not bad and bool(coverage) and min(coverage) >= policy.minimum_per_region, {
        "count": len(design.metadata["ground_bumps_um"]),
        "clearance_failures": bad,
        "coverage_per_ground_region": coverage,
    }
