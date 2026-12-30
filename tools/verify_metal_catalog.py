"""Audit real upstream Metal components, pins, options and raw GDS/OAS readback."""

import argparse
import copy
import json
import logging
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
from shapely.geometry import Point
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402
from edaq.core import Design  # noqa: E402
from edaq.devices.metal_component import import_metal_component  # noqa: E402
from edaq.interfaces.analysis import AnalysisContext  # noqa: E402
from edaq.pdk.metal import MetalProvider  # noqa: E402
from edaq.pdk.metal.runtime import MetalSession  # noqa: E402
from edaq.pdk.qfoundry import to_region  # noqa: E402
from edaq.pdk.technology import MaskLayer  # noqa: E402


def verify(provider, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    provider.catalog.write_manifest(output / "manifest.json")
    records = []
    for identifier, element in sorted(provider.catalog.elements.items()):
        record = {"identifier": identifier, "category": element.category, "source": element.source}
        try:
            session = MetalSession(provider.catalog)
            cls = provider.catalog.component_class(identifier)
            record["base_classes"] = [c.__name__ for c in cls.__mro__[:-1]]
            record["options"] = provider.catalog.parameters(identifier)
            profile = provider.profile(identifier)
            record["profile"] = {
                "kind": profile.kind,
                "qualification": profile.qualification,
                "terminal_roles": profile.terminal_roles,
                "internal_links": profile.internal_links,
                "mechanisms": sorted(profile.mechanisms),
                "metadata": profile.metadata,
            }
            options = {}
            if "QRoute" in record["base_classes"]:
                for name, x, angle in (("left", -1.5, 0), ("right", 1.5, 180)):
                    session.create(
                        "metal.terminations.LaunchpadWirebond",
                        name=name,
                        options={"pos_x": x, "orientation": angle},
                    )
                options = {
                    "pin_inputs": {
                        "start_pin": {"component": "left", "pin": "tie"},
                        "end_pin": {"component": "right", "pin": "tie"},
                    }
                }
                if element.class_name == "RouteMeander":
                    options["total_length"] = "8mm"
                if element.class_name in {"RouteAnchors", "RouteMixed"}:
                    options["anchors"] = {0: np.array([0.0, 0.5])}
                record["fixture"] = "Two native launchpad endpoints 3 mm apart"
                if "anchors" in options:
                    record["fixture"] += "; one explicit off-axis anchor"
            artifact = session.create(identifier, name="subject", options=options)
            geometry = artifact.geometry()
            pin_support = []
            for pin in artifact.ports():
                signal = unary_union(
                    [
                        r["geometry"]
                        for r in geometry
                        if not r["helper"] and not r["subtract"] and r["chip"] == pin["chip"]
                    ]
                )
                marker = element.class_name in {"OpenToGround", "ShortToGround"}
                pin_support.append(
                    {
                        "pin": pin["name"],
                        "physical_conductor": not signal.is_empty
                        and signal.distance(Point(pin["position"])) <= 2e-9,
                        "termination_marker": marker,
                        "width_m": pin["width"],
                        "gap_m": pin["gap"],
                        "direction_deg": pin["direction"],
                    }
                )
            record["composition_support"] = {
                "pins": pin_support,
                "native_layers": sorted({r["layer"] for r in geometry if not r["helper"]}),
                "needs_explicit_layer_binding": any(
                    str(r["layer"]) != "1" for r in geometry if not r["helper"]
                ),
                "endpoint_policy": "actual native pin + physical conductor or explicit termination adapter",
                "pinless_policy": "explicit geometry-region coupling; electrical use requires an adapter",
                "native_dependencies": bool(options.get("pin_inputs")),
                "physical_coupling_calibrated": False,
            }
            record.update(
                status="generated",
                pins=artifact.ports(),
                rows=dict(Counter(row["table"] for row in geometry)),
                invalid_geometry=[row["name"] for row in geometry if not row["geometry"].is_valid],
                metadata=artifact.metadata(),
            )
            record["readback"] = [
                artifact.write(output / f"{identifier}.{extension}") for extension in ("gds", "oas")
            ]
            review_provider = copy.copy(provider)
            # Explicit review-layer bindings, not foundry fabrication approval.
            layers = {"base_metal": MaskLayer(1)}
            bindings = {}
            for layer in {r["layer"] for r in geometry}:
                semantic = "base_metal" if layer == 1 else f"metal_layer_{layer}"
                bindings[str(layer)] = semantic
                layers[semantic] = MaskLayer(layer)
            review_provider.technology = replace(provider.technology, layers=layers)
            design = Design("metal_catalog_import", pdk=review_provider)
            component = import_metal_component(
                design, artifact, name="subject", layer_bindings=bindings
            )
            for row in geometry:
                semantic = (
                    "junction_model" if row["simulation_junction"] else bindings[str(row["layer"])]
                )
                expected = [
                    r
                    for r in geometry
                    if ("junction_model" if r["simulation_junction"] else bindings[str(r["layer"])])
                    == semantic
                    and r["subtract"] == row["subtract"]
                    and r["helper"] == row["helper"]
                ]
                frame = design.geometry.polygons
                imported = frame[
                    (frame.layer == semantic)
                    & (frame["subtract"] == row["subtract"])
                    & (frame.helper == row["helper"])
                ]
                if not (
                    to_region(unary_union([r["geometry"] for r in expected]))
                    ^ to_region(unary_union(list(imported.geometry)))
                ).is_empty():
                    raise ValueError("v4 import differs from native component geometry")
            record["v4_import"] = {
                "passed": True,
                "terminals": len(component.terminals),
                "calculation_revision": AnalysisContext.for_layout(design).revision,
                "binding_scope": "Explicit review layers; no foundry qualification",
            }
        except Exception as exc:
            record.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
        records.append(record)
    report = {
        "schema_version": 1,
        "scope": "Native component generation and raw qgeometry import/export; no routing or fabrication qualification",
        "discovered": len(records),
        "status_counts": dict(Counter(r["status"] for r in records)),
        "elements": records,
        "fabrication_released": False,
    }
    (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    headings = [
        "# Metal source integration matrix",
        "",
        "Generated by tools/verify_metal_catalog.py. Pins/layers are native observations, not process or EM qualification.",
        "",
        "| Model | Generation/import/readback | Native pins | Native layers |",
        "| --- | --- | --- | --- |",
    ]
    for record in records:
        support = record.get("composition_support", {})
        pins = (
            ", ".join(
                p["pin"]
                + (
                    " (marker)"
                    if p["termination_marker"]
                    else "" if p["physical_conductor"] else " (adapter)"
                )
                for p in support.get("pins", [])
            )
            or "none: region/device adapter"
        )
        headings.append(
            f"| {record['identifier']} | {record['status']} | {pins} | {support.get('native_layers', [])} |"
        )
    (output / "integration_matrix.md").write_text("\n".join(headings) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--source", default="")
    parser.add_argument("--output", type=Path, default=state_dir(ROOT) / "artifacts/metal_catalog")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    report = verify(MetalProvider(args.source), args.output)
    print(
        json.dumps(
            {"discovered": report["discovered"], "status_counts": report["status_counts"]}, indent=2
        )
    )
    for row in report["elements"]:
        if row["status"] != "generated":
            print(row["identifier"], row.get("reason"))
    return int(report["status_counts"].get("failed", 0) > 0)


if __name__ == "__main__":
    sys.exit(main())
