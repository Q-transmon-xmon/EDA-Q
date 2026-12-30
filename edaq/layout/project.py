"""Build portable, versioned layout recipes with the existing physical strategies."""

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from edaq.interfaces.analysis import content_revision
from edaq.pdk.registry import get_project_backend, project_backend_names
from edaq.topology import custom_topology
from edaq.topology.spec import CouplingSpec, DeviceSpec

from ._constrained_routing import _LayoutPreflightError


def _write_json(path, data):
    path.write_text(
        json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )


def _load(document, profile, *, available=None):
    if type(document.get("schema_version")) is not int or document["schema_version"] not in {1, 2}:
        raise ValueError("Unsupported layout project schema version")
    if document.keys() - {"schema_version", "name", "topology", "profiles"}:
        raise ValueError("Unknown layout project field")
    name = document["name"]
    if (
        not isinstance(name, str)
        or not name
        or not all(c.isascii() and (c.isalnum() or c in "_-") for c in name)
    ):
        raise ValueError("Project name must contain only ASCII letters, digits, _ or -")
    graph = custom_topology(**document["topology"])
    if not graph.positions:
        from .placement import infer_grid_positions

        graph = infer_grid_positions(graph)
    try:
        spec = document["profiles"][profile]
    except KeyError as exc:
        raise ValueError(f"Unknown project profile {profile!r}") from exc
    if (
        available is not None
        and isinstance(spec["backend"], str)
        and spec["backend"]
        and spec["backend"] not in available
    ):
        # A portable recipe may include a profile for a plugin installed only on
        # another machine. Resolve it when that profile is actually selected.
        return name, graph, spec, None
    backend = get_project_backend(spec["backend"])
    backend.validate(spec, graph, document["schema_version"])
    return name, graph, spec, backend


@dataclass(frozen=True, init=False)
class LayoutProject:
    """Versioned executable layout recipe, independent of machine paths."""

    _payload: str

    def __init__(self, document: dict):
        # Freeze insertion order explicitly when logical positions supplied it.
        if document.get("schema_version") == 2:
            topology = document["topology"]
            document = {
                **document,
                "topology": {
                    **topology,
                    "nodes": topology.get("nodes", list(topology.get("positions", {}))),
                },
            }
        if not document.get("profiles"):
            raise ValueError("A layout project needs at least one PDK profile")
        available = project_backend_names()
        for profile in document["profiles"]:
            _load(document, profile, available=available)
        object.__setattr__(self, "_payload", json.dumps(document, allow_nan=False))

    @property
    def document(self) -> dict:
        """Return independent JSON data for editing or version control."""
        return cast(dict, json.loads(self._payload))

    @classmethod
    def load(cls, path: str | Path) -> "LayoutProject":
        """Read and validate all profile schemas in a v1 or v2 project."""
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def save(self, path: str | Path) -> None:
        """Round-trip a portable project without machine-specific PDK paths."""
        document = self.document
        Path(path).write_text(
            json.dumps(
                document, indent=2, sort_keys=document["schema_version"] == 2, allow_nan=False
            )
            + "\n",
            encoding="utf-8",
        )

    def with_profile_overlay(self, profile: str, changes: dict) -> "LayoutProject":
        """Derive a recipe with parameter overrides while retaining the PDK identity."""
        document = self.document
        if profile not in document["profiles"]:
            raise ValueError(f"Unknown project profile {profile!r}")
        if not isinstance(changes, dict) or {"backend", "pdk_revision"} & changes.keys():
            raise ValueError("An overlay can only override profile parameters")

        def merge(base, patch):
            return {
                **base,
                **{
                    key: (
                        merge(base[key], value)
                        if isinstance(base.get(key), dict) and isinstance(value, dict)
                        else value
                    )
                    for key, value in patch.items()
                },
            }

        document["profiles"][profile] = merge(document["profiles"][profile], changes)
        return LayoutProject(document)

    def make_design(self, profile: str, *, pdk_path: str | Path = ""):
        """Rebuild the selected profile as an editable Design."""
        document = self.document
        name, graph, spec, backend = _load(document, profile)
        provider, revision = _resolve_provider(backend, spec, pdk_path)
        design, _ = backend.export(name, graph, spec, provider, None)
        if document["schema_version"] == 1:
            document = {
                **document,
                "schema_version": 2,
                "topology": {
                    **document["topology"],
                    "nodes": list(graph.nodes),
                },
            }
        document["profiles"][profile]["pdk_revision"] = revision
        design._layout_recipe = LayoutProject(document)
        design._layout_profile = profile
        from edaq.interfaces.analysis import AnalysisContext

        design._layout_revision = AnalysisContext.for_layout(design).revision
        return design


def _pdk_revision(provider):
    from edaq.pdk.providers import ReferenceTestProvider

    provenance = provider.provenance()
    if type(provider) is ReferenceTestProvider:
        return content_revision({"technology": asdict(provider.technology), "source": provenance})
    root = Path(provenance["root"])
    hashes = provenance.get("resources_sha256", provenance.get("sha256"))
    resources = {
        (
            Path(path).relative_to(root) if Path(path).is_absolute() else Path(path)
        ).as_posix(): digest
        for path, digest in hashes.items()
    }
    snapshot = {
        "provider": provenance["provider"],
        "technology": asdict(provider.technology),
        "resources": resources,
        "source_project": provenance.get("source_project_sha256"),
    }
    if "additional_sources_sha256" in provenance:
        snapshot["additional_sources"] = provenance["additional_sources_sha256"]
    return content_revision(snapshot)


def _resolve_provider(backend, spec, path):
    provider = backend.provider(path)
    revision = _pdk_revision(provider)
    if spec.get("pdk_revision", revision) != revision:
        raise ValueError(f"PDK revision mismatch. Resolved revision is {revision}")
    return provider, revision


def _die(files, cell, size, *, positive=(), negative=(), mirror=False, ground_plane=False):
    return {
        "files": files,
        "cell": cell,
        "size_m": size,
        "positive_layers": list(positive),
        "negative_layers": list(negative),
        "mirror_x": mirror,
        "ground_plane": ground_plane,
    }


def _export_qfoundry(name, graph, spec, provider, output):
    from edaq.packaging import GroundBumpPolicy

    from .assembly import build_layout
    from .placement import place_topology
    from .routing import RoutingPolicy

    couplings = {}
    edge_indices = {frozenset(pair): i for i, pair in enumerate(graph.edges)}
    for item in spec.get("couplings", []):
        left, right = item["edge"]
        index = edge_indices.get(frozenset((left, right)))
        if index is None or index in couplings:
            raise ValueError(f"Invalid or repeated coupler override {left}/{right}")
        options = {k: v for k, v in item.items() if k not in {"edge", "model", "name"}}
        couplings[index] = CouplingSpec(
            item.get("name", f"C{index:03d}"),
            left,
            right,
            item.get("model", spec["coupler"]),
            **options,
        )
    topology = graph.select_models(
        qubit=spec["model"],
        coupler=spec["coupler"],
        devices={
            node: DeviceSpec(node, item.get("model", spec["model"]), item.get("options", {}))
            for node, item in spec.get("devices", {}).items()
        },
        couplings=couplings,
    )
    design = build_layout(
        topology,
        spec.get("placement_m") or place_topology(graph, pitch=spec["pitch_m"]),
        pdk=provider,
        routing=RoutingPolicy(**spec.get("routing", {})),
        name=name,
        packaging=GroundBumpPolicy(**spec["ground_bumps"]) if "ground_bumps" in spec else None,
        validate=output is None,
    )
    if output is None:
        return design, {}
    return design, _write_dual_masks(design, output)


def _write_dual_masks(design, output):
    """Use identical mask polarity, cell names and transforms for export and review."""
    from edaq.export import export_compiled

    paths = export_compiled(design, output)
    name = design.name
    mask = design.pdk.technology.layers["base_metal"]
    layers = [(mask.layer, mask.datatype)]
    return {
        chip: _die(
            {ext: Path(paths[f"{chip}_{ext}"]).name for ext in ("gds", "oas")},
            f"{name}_{chip}".upper(),
            design.chips[chip]["size"],
            positive=layers if mask.polarity == "positive" else (),
            negative=layers if mask.polarity == "negative" else (),
            mirror=chip == "carrier",
            ground_plane=True,
        )
        for chip in ("quantum", "carrier")
    }


def _export_metal(name, graph, spec, provider, output):
    from edaq.devices.metal_profiles import SQUID_POCKET_MODELS

    from .metal_prototype import GRID_MODELS, build_metal_grid_prototype
    from .metal_q36 import build_metal_q36

    strategy = spec.get("strategy", "grid")
    models = {node: spec.get("devices", {}).get(node, spec["model"]) for node in graph.nodes}
    if strategy not in {"grid", "full"}:
        raise ValueError(f"Unknown Metal strategy {strategy!r}")
    available = GRID_MODELS if strategy == "grid" else SQUID_POCKET_MODELS
    supported = {f"metal.qubits.{model}" for model in available}
    for node, model in models.items():
        if model not in supported:
            raise ValueError(f"{node}: {model} has no {strategy} Metal port/termination profile")
        provider.technology.require_model(model)
    profiles = {n: model.removeprefix("metal.qubits.") for n, model in models.items()}
    if strategy == "full":
        assembly = build_metal_q36(
            graph,
            provider=provider,
            pitch=spec["pitch_m"],
            profiles=profiles,
            coupler_options=spec.get("coupler_options"),
            package_layout=spec.get("package_layout", "four_sides"),
            pad_pitch=spec.get("pad_pitch_m", 210e-6),
        )
        prototype = assembly.prototype
        writer = assembly.write
    else:
        prototype = build_metal_grid_prototype(
            graph,
            provider=provider,
            pitch=spec["pitch_m"],
            profiles=profiles,
            coupler_options=spec.get("coupler_options"),
            route_radius=provider.technology.profile("resonator").radius,
        )
        writer = prototype.write
    prototype.design.name = name
    if output is None:
        return prototype.design, {}
    writer(output)
    layer = provider.technology.layers["base_metal"]
    for rows in prototype.rows.values():
        for row in rows:
            if not (row["subtract"] or row["helper"]) and (
                int(row["layer"]),
                int(row.get("datatype_base", 0)),
            ) != (layer.layer, layer.datatype):
                raise ValueError("Metal grid DC extraction requires one review conductor layer")
    pair = (layer.layer, 4 * layer.datatype)
    dies = {
        "main": _die(
            {"gds": "layout.gds", "oas": "layout.oas"},
            "main",
            prototype.design.chips["main"]["size"],
            positive=[pair],
        )
    }
    if strategy == "full":
        dies["carrier"] = _die(
            {"gds": "layout.gds", "oas": "layout.oas"},
            "carrier",
            prototype.design.chips["carrier"]["size"],
            positive=[pair],
            negative=[(layer.layer, pair[1] + 1)],
            ground_plane=True,
        )
    return prototype.design, dies


def _export_kqcircuits(name, graph, spec, provider, output):
    from ._kqc_project import _resolve_topology
    from .kqcircuits_composition import KQLayout

    layout = KQLayout(provider, name=name, chip_size=tuple(spec["chip_size_m"]))
    terminations = {(n, p): policy for n, p, policy in spec.get("terminations", [])}
    try:
        devices, plans = _resolve_topology(layout, graph, spec, terminations)
        layout.place_topology(
            graph,
            devices,
            pitch=spec["pitch_m"],
            route_plans=plans,
            terminations=terminations,
        )
    except _LayoutPreflightError as exc:
        if output is not None:
            _write_json(output / "routing-report.json", exc.report)
        raise
    report = (
        layout.route_group(
            plans,
            constraints=spec.get("route_constraints"),
            keepouts=spec.get("keepouts", ()),
            matched_groups=spec.get("matched_groups", ()),
            markers=output / "routing.lyrdb" if output is not None else None,
            marker_cell="EDAQ_KQC",
        )
        if plans
        else {"passed": True}
    )
    report["edge_ports"] = {
        plan.name: [(ep.component, ep.terminal) for ep in plan.endpoints] for plan in plans
    }
    report["orientations_deg"] = {
        node: float(layout.cells[node].parse_options().orientation) for node in graph.nodes
    }
    if output is not None:
        _write_json(output / "routing-report.json", report)
    if not report["passed"]:
        raise _LayoutPreflightError(report, "Native routing failed")
    design = layout.to_design()
    if output is None:
        return design, {}
    layout.write(output)
    layers = provider.technology.layers
    faces = {net.chip for net in design.connectivity.nets.values()}
    return design, {
        face: _die(
            {"gds": "layout.gds", "oas": "layout.oas"},
            "EDAQ_KQC",
            design.chips[face]["size"],
            positive=[
                (
                    layers[f"{face}_base_metal_addition"].layer,
                    layers[f"{face}_base_metal_addition"].datatype,
                )
            ],
            negative=[
                (layer.layer, layer.datatype)
                for key in (
                    f"{face}_base_metal_gap",
                    "base_metal" if face == "1t1" else f"{face}_base_metal_gap_wo_grid",
                    f"{face}_base_metal_gap_for_EBL",
                )
                if (layer := layers.get(key)) is not None
            ],
            ground_plane=True,
        )
        for face in sorted(faces)
    }


def _net_manifest(design, dies):
    nets = []
    for name, net in sorted(design.connectivity.nets.items()):
        endpoints = []
        for endpoint in net.endpoints:
            terminal = design.get_component(endpoint.component).get_terminal(endpoint.terminal)
            endpoints.append(
                {
                    "component": endpoint.component,
                    "terminal": endpoint.terminal,
                    "position_m": terminal.position,
                }
            )
        nets.append(
            {
                "name": name,
                "chip": net.chip,
                "endpoints": endpoints,
                "grounded": net.role in {"qubit_flux", "coupler_flux"},
            }
        )
    if not nets or any(net["chip"] not in dies for net in nets):
        raise ValueError("Project export is missing DC nets or their die layer mappings")
    transitions = []
    if design.metadata.get("ground_bumps_um"):
        layers = design.pdk.technology.bonding_layers
        landings = [
            {
                "die": die,
                "masks": [
                    (layers[die][key].layer, layers[die][key].datatype) for key in ("ubm", "bump")
                ],
            }
            for die in ("quantum", "carrier")
        ]
        transitions = [
            {
                "name": f"GND_BUMP_{i:03d}",
                "kind": "bump",
                "grounded": True,
                "position_m": [x * 1e-6, y * 1e-6],
                "landings": landings,
            }
            for i, (x, y) in enumerate(design.metadata["ground_bumps_um"])
        ]
    return {"schema_version": 2, "dies": dies, "nets": nets, "transitions": transitions}


def build_layout_project(
    path: str | Path | LayoutProject,
    profile: str,
    directory: str | Path,
    *,
    pdk_path: str | Path = "",
    reference: str | Path | None = None,
    drc_executable: str | Path | None = None,
) -> dict:
    """Build a versioned project and verify both exported layout formats.

    Each profile identifies its physical strategy and native models. PDK paths
    are machine configuration. An optional pdk_revision pins process and source
    content. Use a separate output directory for each concurrent build. The
    output contains the recipe, extraction inputs and results.
    """
    from .extracted_connectivity import verify_exported_connectivity

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    report = {"passed": False, "status": "building", "profile": profile}
    report_path = directory / "project-report.json"
    _write_json(report_path, report)
    # Standalone verification needs a manifest from the same run as the masks.
    (directory / "connectivity-check.json").unlink(missing_ok=True)
    try:
        project = path if isinstance(path, LayoutProject) else LayoutProject.load(path)
        document = project.document
        name, graph, spec, backend = _load(document, profile)
        provider, revision = _resolve_provider(backend, spec, pdk_path)
        report.update(
            backend=spec["backend"],
            pdk_revision=revision,
            project_revision=content_revision(document),
            fabrication_released=False,
        )
        with TemporaryDirectory(prefix=".build-", dir=directory) as staging:
            output = Path(staging)
            try:
                design, dies = backend.export(name, graph, spec, provider, output)
            except _LayoutPreflightError:
                for filename in ("routing-report.json", "routing.lyrdb"):
                    artifact = output / filename
                    if artifact.exists():
                        artifact.replace(directory / filename)
                raise
            project.save(output / "project.json")
            locked = project.document
            locked["profiles"][profile]["pdk_revision"] = revision
            LayoutProject(locked).save(output / "project.lock.json")
            manifest = output / "connectivity-check.json"
            _write_json(manifest, _net_manifest(design, dies))
            checks = [verify_exported_connectivity(output, format=ext) for ext in ("gds", "oas")]
            passed = all(check["passed"] for check in checks)
            report.update(
                passed=passed,
                connectivity_passed=passed,
                drc_status="not_requested",
                status="verified" if passed else "connectivity_failed",
                nodes=len(graph.nodes),
                topology_edges=len(graph.edges),
                extracted_connectivity=checks,
            )
            if drc_executable is not None:
                if backend.run_drc is None:
                    raise ValueError("The selected PDK has no configured foundry DRC deck")
                process_drc = {
                    die: backend.run_drc(
                        output / die_spec["files"]["oas"],
                        output / f"{die}.lyrdb",
                        pdk_path=provider.root,
                        executable=drc_executable,
                        cell=die_spec["cell"],
                        size_m=die_spec["size_m"],
                    )
                    for die, die_spec in dies.items()
                }
                report["process_drc"] = process_drc
                results = list(process_drc.values())
                if results and all(result["passed"] for result in results):
                    report["drc_status"] = "clean"
                else:
                    backend_error = not results or any(
                        result["status"] != "violations" and not result["passed"]
                        for result in results
                    )
                    report["drc_status"] = "backend_error" if backend_error else "violations"
                    report.update(passed=False, status=f"drc_{report['drc_status']}")
            if reference is not None:
                baseline = json.loads(Path(reference).read_text(encoding="utf-8"))
                actual = [
                    (c["format"], c["connectivity_revision"], c["geometry_revision"])
                    for c in checks
                ]
                expected = [
                    (c["format"], c["connectivity_revision"], c["geometry_revision"])
                    for c in baseline["extracted_connectivity"]
                ]
                same = (
                    baseline.get("connectivity_passed", baseline["passed"])
                    and baseline["pdk_revision"] == revision
                    and actual == expected
                )
                report["reproduction"] = {"passed": same, "reference": Path(reference).name}
                if not same:
                    report.update(passed=False, status="reproduction_mismatch")
            for artifact in output.iterdir():
                if artifact != manifest:
                    artifact.replace(directory / artifact.name)
            manifest.replace(directory / manifest.name)
    except Exception as exc:
        report.update(passed=False, status="build_failed", error=str(exc))
        if isinstance(exc, _LayoutPreflightError):
            report["diagnostics"] = exc.report
        _write_json(report_path, report)
        raise
    _write_json(report_path, report)
    if not report["passed"]:
        raise ValueError(f"Project verification failed ({report['status']}). See {report_path}")
    return report


def _main():
    """Build a JSON layout project or independently recheck its exported conductors."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("project")
    build.add_argument("--profile", required=True)
    build.add_argument("--output", required=True)
    build.add_argument("--pdk-path", default="")
    build.add_argument("--reference")
    build.add_argument("--drc-executable")
    verify = commands.add_parser("verify")
    verify.add_argument("directory")
    verify.add_argument("--format", choices=("gds", "oas"), default="gds")
    args = parser.parse_args()
    try:
        if args.command == "build":
            report = build_layout_project(
                args.project,
                args.profile,
                args.output,
                pdk_path=args.pdk_path,
                reference=args.reference,
                drc_executable=args.drc_executable,
            )
        else:
            from .extracted_connectivity import verify_exported_connectivity

            report = verify_exported_connectivity(args.directory, format=args.format)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as exc:
        parser.exit(1, f"edaq-project: {exc}\n")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(_main())
