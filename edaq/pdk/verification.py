"""Native catalog generation and exact polygon roundtrip, without routing claims."""

import hashlib
import json
from pathlib import Path

import klayout.db as kdb

from .native import NativeCellError


def verify_catalog(catalog, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    manifest = catalog.manifest()
    catalog.write_manifest(output / "manifest.json")
    records = []
    for identifier, element in catalog.elements.items():
        record = {"element": identifier, "kind": element.kind, "source": element.source}
        try:
            native = catalog.create(identifier)
            checks, files = [], {}
            for extension in ("gds", "oas"):
                path = output / f"{identifier}.{extension}"
                native.write(path)
                loaded = kdb.Layout()
                loaded.read(str(path))
                top = loaded.top_cell()
                source_layers = set(native.layers())
                actual_layers = {
                    (p.layer, p.datatype)
                    for p in loaded.layer_infos()
                    if not top.bbox(loaded.layer(p)).empty()
                }
                for layer, datatype in sorted(source_layers | actual_layers):
                    before = kdb.Region(
                        native.cell.begin_shapes_rec(native.layout.layer(layer, datatype))
                    ).merged()
                    after = kdb.Region(top.begin_shapes_rec(loaded.layer(layer, datatype))).merged()
                    delta = (before ^ after).merged()
                    checks.append(
                        {
                            "format": extension,
                            "layer": [layer, datatype],
                            "passed": delta.is_empty(),
                            "xor_area_um2": delta.area() * 1e-6,
                        }
                    )
                files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            record.update(
                status="source_empty" if native.cell.bbox().empty() else "generated",
                passed=all(check["passed"] for check in checks),
                checks=checks,
                parameters={key: str(value) for key, value in native.parameters.items()},
                native_ports=native.ports(),
                adaptations=native.adaptations,
                files_sha256=files,
            )
        except NativeCellError as exc:
            record.update(
                status="dependency_unavailable" if element.kind == "external" else "failed",
                passed=element.kind == "external",
                reason=str(exc),
            )
        except Exception as exc:
            record.update(status="failed", passed=False, reason=f"{type(exc).__name__}: {exc}")
        records.append(record)
    shipped = [r for r in records if r["kind"] != "external"]
    report = {
        "schema_version": 1,
        "scope": "Native geometry generation and exact GDS/OAS polygon readback",
        "shipped_elements": len(shipped),
        "external_dependencies": len(records) - len(shipped),
        "shipped_passed": all(r["passed"] for r in shipped),
        "all_external_available": all(
            r["status"] == "generated" for r in records if r["kind"] == "external"
        ),
        "resources_sha256": manifest["resources_sha256"],
        "elements": records,
        "routing_qualified": False,
        "fabrication_released": False,
    }
    (output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
