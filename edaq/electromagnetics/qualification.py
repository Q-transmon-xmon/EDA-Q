"""Revision-bound EM inputs; only a registered solver can produce results."""

import math
from dataclasses import asdict, replace

from edaq.interfaces.analysis import (
    AnalysisContext,
    BackendUnavailable,
    CalculationRequest,
    content_revision,
    layout_snapshot,
)
from edaq.pdk.qualification import ProcessEvidence, qualify_process

from .stack import EMStack
from .study import EMPort, EMService, EMStudy, EMWavePort, _select_backend


def _evidence(design, evidence):
    if evidence is None:
        evidence = getattr(design.pdk, "process_evidence", None)
        if callable(evidence):
            evidence = evidence(design)
    if evidence is None:
        return ProcessEvidence()
    if not isinstance(evidence, ProcessEvidence):
        raise TypeError("The process provider must supply ProcessEvidence")
    return evidence


def _physical_study(design, evidence, study, package_ports):
    if not isinstance(study, EMStudy):
        raise TypeError("Specify an EMStudy for a native qualification")
    stack = EMStack.from_process(design, evidence)
    if study.stack is not None and study.stack != stack:
        raise ValueError("Study stack differs from the revisioned process evidence")
    ports: dict[str, EMPort | EMWavePort] = {p.name: p for p in study.ports}
    ports.update({wave.name: wave for wave in study.wave_ports})
    for item in package_ports:
        name = item["name"]
        if name not in ports:
            raise ValueError(f"No physical excitation for package port {name!r}")
        port = ports[name]
        if "position" in item:
            terminal = design.get_component(item["component"]).get_terminal(item["terminal"])
            if (
                terminal.chip != item["chip"]
                or math.dist(terminal.position, item["position"]) > 1e-9
            ):
                raise ValueError(f"Stale package terminal {name!r}")
            planes = [
                p
                for p in stack.metals
                if p.chip == terminal.chip and (port.z_m is None or p.z_m == port.z_m)
            ]
            if len(planes) != 1:
                raise ValueError(f"Specify the physical elevation for package port {name!r}")
            center = tuple(
                a + b for a, b in zip(terminal.position, planes[0].origin_m, strict=True)
            )
            signal: tuple[float, ...] = port.signal_m
            if isinstance(port, EMPort) and port.second_gap_m is not None:
                signal = tuple(
                    (a + b) / 2 for a, b in zip(signal, port.second_gap_m[0], strict=True)
                )
            if math.dist(signal, center) > 1e-9:
                raise ValueError(f"Excitation differs from package reference plane {name!r}")
    points = tuple(tuple(p) for p in evidence.ground_return.get("points_m", ()))
    if points and study.ground_points_m and points != study.ground_points_m:
        raise ValueError("Ground points differ from process evidence")
    junctions = evidence.junction.get("ports", {})
    if junctions.keys() - {port.name for port in study.ports}:
        raise ValueError("Process evidence refers to an absent Josephson junction port")
    physical_ports = []
    for port in study.ports:
        if port.name in junctions:
            model = junctions[port.name]
            current = model.get("critical_current_A")
            capacitance = model.get("capacitance_F")
            if not current or current <= 0 or capacitance is None or capacitance < 0:
                raise ValueError(f"Invalid process junction model for {port.name!r}")
            port = replace(
                port,
                resistance_ohm=0,
                inductance_h=6.62607015e-34 / (4 * math.pi * 1.602176634e-19 * current),
                capacitance_f=capacitance,
            )
        physical_ports.append(port)
    return replace(
        study,
        stack=stack,
        ports=tuple(physical_ports),
        ground_points_m=points or study.ground_points_m,
    )


def build_em_request(
    design, package_ports=(), *, evidence=None, mesh_policy=None, backend=None, study=None
) -> CalculationRequest:
    """Bind layout and process evidence to a native study or a legacy calculation."""
    evidence = _evidence(design, evidence)
    model = layout_snapshot(design)
    model["layout_revision"] = content_revision(model)
    model["process_evidence"] = asdict(evidence)
    model["process_revision"] = evidence.revision
    model["ports"] = [
        {
            "reference_plane": "native_launchpad_tie",
            "reference_conductor": "GND",
            "deembedding_m": 0.0,
            **dict(port),
        }
        for port in package_ports
    ]
    model["mesh_policy"] = mesh_policy or {
        "status": "requires_solver_configuration",
        "gap_refinement": True,
        "junction_representation": "two lumped sheets per SQUID; no fabricated JJ mask",
    }
    if study is not None:
        physical = _physical_study(design, evidence, study, model["ports"])
        if mesh_policy and "max_element_m" in mesh_policy:
            physical = replace(physical, max_element_m=mesh_policy["max_element_m"])
        model["em_study"] = asdict(physical)
    return CalculationRequest(
        "electromagnetics.solve",
        AnalysisContext(design.name, content_revision(model), model["technology"]["name"]),
        options={"requested_backend": backend},
        model=model,
    )


def qualify_em(
    design, package_ports=(), *, service, evidence=None, mesh_policy=None, backend=None, study=None
):
    """Solve a process-bound study and compare physical outputs on successive meshes."""
    evidence = _evidence(design, evidence)
    request = build_em_request(
        design,
        package_ports,
        evidence=evidence,
        mesh_policy=mesh_policy,
        backend=backend,
        study=study,
    )
    # Capability failure must be observable to callers.  Do not silently
    # manufacture a frequency, coupling or solved status from the drawing.
    capabilities = service.capabilities()
    if isinstance(service, EMService):
        configured = _select_backend(capabilities, backend)
    elif request.operation in capabilities:
        configured = capabilities[request.operation]
    else:
        return service.evaluate(request)
    if backend is not None and backend != configured:
        raise BackendUnavailable(
            f"Requested EM backend {backend!r}; configured backend is {configured!r}"
        )
    if study is None:
        missing = qualify_process(design, evidence)["missing_evidence"]
    else:
        missing = [] if evidence.source else ["process source"]
        used = {(r["chip"], r["layer"]) for r in request.model["geometry"]}
        bound = {
            (plane["chip"], layer)
            for plane in request.model["em_study"]["stack"]["metals"]
            for layer in (*plane["layers"], *plane["etch_layers"], plane["ground_outline_layer"])
        }
        excluded = {(r["chip"], r["layer"]) for r in evidence.excluded_masks}
        missing.extend(
            f"physical mask model for {chip}.{layer}"
            for chip, layer in sorted(used - bound - excluded)
        )
        for row in evidence.stackup:
            if not evidence.materials[row["material"]].get("source"):
                missing.append(f"material source for {row['material']}")
        if evidence.bonding.get("links") and not evidence.bonding.get("source"):
            missing.append("package link source")
        if evidence.junction.get("ports") and not evidence.junction.get("source"):
            missing.append("junction source")
        if design.metadata.get("ground_contact_plan") and not (
            design.metadata["ground_contact_plan"].get("physical_contacts_created")
            or evidence.bonding.get("links")
        ):
            missing.append("physical bonding geometry for ground reservations")
        if (
            evidence.ground_return.get("layout_revision", request.model["layout_revision"])
            != request.model["layout_revision"]
        ):
            missing.append("ground return layout revision")
    if missing:
        raise ValueError("EM process inputs are incomplete: " + ", ".join(missing))
    policy = request.model["mesh_policy"]
    size = policy.get("max_element_m")
    convergence = policy.get("convergence", {})
    tolerance = convergence.get("relative_tolerance") if isinstance(convergence, dict) else None
    passes = convergence.get("max_passes") if isinstance(convergence, dict) else None
    if (
        policy.get("solver") != configured
        or not isinstance(size, (int, float))
        or not math.isfinite(size)
        or size <= 0
        or not isinstance(tolerance, (int, float))
        or not 0 < tolerance < 1
        or not isinstance(passes, int)
        or passes < 2
    ):
        raise ValueError("EM mesh and convergence policy must be configured")
    if study is None:
        return service.evaluate(request)
    previous = None
    history = []
    for level in range(passes):
        mesh = size * 0.7**level
        spec = {**request.model["em_study"], "max_element_m": mesh}
        if spec.get("min_element_m") is not None:
            spec["min_element_m"] *= 0.7**level
        model = {**request.model, "em_study": spec}
        refined = replace(
            request, model=model, context=replace(request.context, revision=content_revision(model))
        )
        result = service.evaluate(refined)
        keys = convergence.get("outputs", tuple(result.outputs))
        if not keys or not set(keys) <= result.outputs.keys():
            raise ValueError("Mesh convergence requires named physical solver outputs")
        values = {key: result.outputs[key] for key in keys}
        record = {
            "mesh_m": mesh,
            "request_id": result.request_id,
            "directory": result.evidence.get("directory"),
        }
        history.append(record)
        native_checks = result.evidence.get("convergence", {})
        native_failed = (
            any(
                isinstance(entry, dict) and entry.get("converged") is False
                for entry in native_checks.values()
            )
            if isinstance(native_checks, dict)
            else False
        )
        record["native_convergence"] = native_checks
        if previous is not None:
            if previous.keys() != values.keys():
                raise RuntimeError("Physical outputs changed between mesh passes")
            errors = {}
            for key, quantity in values.items():
                old = previous[key].to(quantity.unit).value
                scale = max(abs(old), abs(quantity.value))
                errors[key] = abs(quantity.value - old) / scale if scale else 0.0
            record["relative_changes"] = errors
            if max(errors.values()) <= tolerance and not native_failed:
                return replace(
                    result,
                    evidence={
                        **result.evidence,
                        "mesh_history": history,
                        "process_revision": evidence.revision,
                        "layout_revision": model["layout_revision"],
                        "mesh_converged": True,
                        "fabrication_released": False,
                    },
                )
        previous = values
    raise RuntimeError(f"Mesh convergence tolerance {tolerance:g} was not reached: {history}")
