"""Build physical layout from selected topology models and placement."""

from dataclasses import asdict

from edaq.core.design import Design
from edaq.devices.defaults import default_library
from edaq.interfaces.connections import resolve_couplings, terminal_states
from edaq.layout.routing import RoutingPolicy, route_bands, route_geosynth
from edaq.pdk.technology import require_backend, require_primitives


def build_layout(
    topology,
    placement,
    *,
    pdk,
    library=None,
    routing=None,
    router=None,
    packaging=None,
    name="layout",
    validate=True,
):
    topology.validate(placement)
    require_backend(pdk)
    library = library or default_library()
    policy = routing or RoutingPolicy()
    if policy.route_model not in library.routes:
        raise ValueError(f"Unknown route model {policy.route_model!r}; register an adapter")
    # Validate every model before constructing any geometry.
    for spec in topology.devices:
        if spec.model not in library.devices:
            raise ValueError(f"Unknown device model {spec.model!r}; register an adapter")
        model = library.devices[spec.model]
        pdk.technology.require_model(model.process_model)
        require_primitives(pdk, *model.primitives)
    for edge in topology.couplings:
        if edge.model not in library.couplers:
            raise ValueError(f"Unknown coupler model {edge.model!r}; register an adapter")
    design = Design(name, chip_size=(policy.qubit_die or 20e-3,) * 2, pdk=pdk)
    design.add_chip("quantum", (policy.qubit_die or 20e-3,) * 2)
    design.add_chip("carrier", (policy.carrier_die or 24e-3,) * 2)
    devices = []
    for spec in topology.devices:
        if set(spec.options) & {"pos_x", "pos_y", "chip"}:
            raise ValueError("Device pose belongs to placement, not model options")
        x, y = placement[spec.name]
        devices.append(
            library.devices[spec.model].create(
                design, spec.name, chip="quantum", pos_x=x, pos_y=y, **spec.options
            )
        )
    assignments = resolve_couplings(design, topology)
    couplers = []
    for edge in topology.couplings:
        gap = edge.gap if edge.gap is not None else pdk.technology.rules.capacitive_gap
        if gap < pdk.technology.rules.min_space:
            raise ValueError(f"{edge.name}: requested capacitive gap violates PDK spacing")
        a, b = assignments[edge.name]
        couplers.append(library.couplers[edge.model](design, edge, a, b, gap))
    if policy.qubit_die is None:
        boxes = [c.get_bounding_box() for c in [*devices, *couplers]]
        design.chips["quantum"]["size"] = tuple(
            max(20e-3, 2 * max(abs(b[axis]) for b in boxes for axis in (i, i + 2)) + 2e-3)
            for i in (0, 1)
        )
    strategy = router or (route_geosynth if policy.algorithm == "geosynth" else route_bands)
    strategy(design, devices, couplers, policy, route_factory=library.routes[policy.route_model])
    design.metadata.update(
        {
            "topology": asdict(topology),
            "placement": placement,
            "terminal_states": terminal_states(design),
            "technology": pdk.technology.name,
            "pdk_provenance": pdk.provenance(),
            "fabrication_released": False,
            "compiled": True,
            "router": f"{strategy.__module__}.{strategy.__qualname__}",
        }
    )
    if packaging is not None:
        from edaq.packaging import plan_ground_bumps

        plan_ground_bumps(design, packaging)
    if validate:
        from edaq.verification import validate_compiled

        report = validate_compiled(design)
        design.metadata["verification"] = report
        if not report["geometry_passed"]:
            failed = [c["name"] for c in report["checks"] if not c["passed"]]
            raise ValueError(f"Compiled layout violates {failed}; inspect with validate=False")
    from edaq.interfaces.analysis import AnalysisContext

    design.metadata["analysis_context"] = asdict(AnalysisContext.for_layout(design))
    return design
