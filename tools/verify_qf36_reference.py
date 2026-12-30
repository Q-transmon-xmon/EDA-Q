"""Independent, live scpd comparison. Never imported by the component library."""

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402


def verify_reference(design, output, reference):
    sys.path.insert(0, str(reference))
    from designs.qf36.tqtc.layout import build
    from designs.qf36.tqtc.verification import verify

    from edaq.pdk.qfoundry import DBU, to_region
    from edaq.qf36_masks import compile_masks, read_layer

    fresh = build()
    masks = compile_masks(design)
    differences = []

    def compare(name, actual, expected):
        xor = (actual ^ expected).merged()
        if not xor.is_empty():
            differences.append(dict(name=name, xor_area_um2=xor.area() * DBU**2))

    by_name = {d.component.name: d for d in masks.devices}
    for item in fresh.devices:
        actual = by_name[item.name]
        compare(item.name + ".metal", actual.metal, item.metal)
        compare(item.name + ".envelope", actual.envelope, item.envelope)
        for i, island in enumerate(item.islands):
            compare(item.name + f".island_{i}", to_region(actual.component.islands[i]), island)
    actual_routes = {n.component.name: n for n in masks.routes}
    for item in fresh.nets:
        actual = actual_routes[item.name]
        compare(item.name + ".core", actual.core, item.core)
        compare(item.name + ".envelope", actual.envelope, item.envelope)
        if (
            len(item.points) != len(actual.component.centerline_points)
            or max(
                abs(actual.component.get_length() * 1e6 - item.length),
                *(
                    abs(a - b * 1e6)
                    for p, q in zip(item.points, actual.component.centerline_points, strict=False)
                    for a, b in zip(p, q, strict=False)
                ),
            )
            > 1e-6
        ):
            differences.append(dict(name=item.name + ".path_or_length"))
        ports = [(x * 1e6, y * 1e6) for x, y in actual.component.package_ports]
        if len(ports) != len(item.ports) or any(
            abs(a - b) > 1e-6
            for p, q in zip(ports, item.ports, strict=False)
            for a, b in zip(p, q, strict=False)
        ):
            differences.append(dict(name=item.name + ".package_ports"))
    compare("quantum_gap", read_layer(output / "qf36_tqtc_qubit.gds", (1, 0)), fresh.qubit_gap)
    compare(
        "carrier_gap", read_layer(output / "qf36_tqtc_carrier.gds", (1, 0), True), fresh.carrier_gap
    )
    compare("quantum_ground", masks.quantum_ground, fresh.qubit_ground)
    compare("carrier_ground", masks.carrier_ground, fresh.carrier_ground)
    if masks.bumps != fresh.bumps:
        differences.append(dict(name="ground_bump_centers"))
    # The existing scpd verifier reads our exported files, including both OASIS files.
    audit = verify(fresh, output)
    sources = [
        reference / "designs/qf36/geometry.py",
        *sorted((reference / "designs/qf36/tqtc").glob("*.py")),
    ]
    result = dict(
        reference=str(reference / "designs/qf36/tqtc"),
        fresh_reference_build=True,
        geometry_differences=differences,
        compared_devices=len(fresh.devices),
        compared_carrier_nets=len(fresh.nets),
        scpd_checks_passed=sum(c["passed"] for c in audit["checks"]),
        scpd_checks_total=len(audit["checks"]),
        scpd_checks=audit["checks"],
        exact_reference_match=not differences and audit["geometry_passed"],
        fabrication_released=False,
        reference_source_sha256={
            str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources
        },
    )
    (output / "reference_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=state_dir(ROOT) / "artifacts/qf36")
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    from edaq.qf36 import build_qf36, export_qf36

    design = build_qf36()
    export_qf36(design, args.output)
    result = verify_reference(design, args.output, args.reference)
    if args.render:
        from edaq.renderers.qf36_review import render_qf36

        render_qf36(design, args.output)
    print(
        json.dumps(
            {
                k: v
                for k, v in result.items()
                if k not in {"scpd_checks", "reference_source_sha256"}
            },
            indent=2,
        )
    )
    return 0 if result["exact_reference_match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
