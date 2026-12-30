"""Local Q36 half-wave readout cell and two-port reduced-order verification.

The capacitance coefficients below are illustrative design assumptions.
The generated layout uses the actual QFoundry SQUID and EDA-Q CPW geometry.
The OASIS file overlays both dies for local review. Use a new run directory:

    python -m examples.qsteer_readout --directory runs/readout --trials 25

Add --layout-only for length tuning or --qsteer-model MODEL to use the
original QSteer chat client with its configured checkout on PYTHONPATH.
"""

import argparse
import json
import math
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path

from scipy.optimize import brentq

from edaq.core import Component, Design, Param
from edaq.elements.qf36_geometry import cpw_regions
from edaq.equivalent_circuit import CircuitElement, CircuitModel, calculate_equivalent_circuit
from edaq.interfaces.analysis import (
    AnalysisContext,
    CalculationRequest,
    CalculationResult,
    Quantity,
    content_revision,
)
from edaq.optimization import (
    CandidateRejected,
    Goal,
    OptimizationProblem,
    QSteerStrategy,
    Stage,
    Variable,
    coordinate_search,
    run_optimization,
)
from edaq.pdk.providers import QFoundryProvider
from edaq.pdk.qfoundry import box, pdk_root, to_shapely
from examples.q36_tunable.devices import device
from examples.q36_tunable.layout import resonator_points


@dataclass(frozen=True)
class ReadoutParameters:
    span_um: float = 1100.0
    island_height_um: float = 84.0
    coupling_um: float = 250.0

    def __post_init__(self):
        # Domain of this fixed-port local cell and its low-order capacitance estimates.
        for value, low, high in (
            (self.span_um, 850, 1350),
            (self.island_height_um, 62, 116),
            (self.coupling_um, 125, 375),
        ):
            if not low <= value <= high:
                raise ValueError("Candidate lies outside the local readout geometry/model domain")


@dataclass(frozen=True)
class ReadoutModel:
    """Explicit screen assumptions; replace effective capacitances with calibration or EM."""

    eps_eff: float = 5.45451661267945
    line_ohm: float = 50.0
    feed_ohm: float = 50.0
    shunt_ff_at_84um: float = 80.0
    junction_pair_ff: float = 7.049
    ej_over_h_ghz: float = 15.0
    qubit_coupling_ff: float = 4.0
    feed_coupling_ff_per_um: float = 0.055

    def __post_init__(self):
        if not all(math.isfinite(v) and v > 0 for v in asdict(self).values()):
            raise ValueError("All readout model inputs must be positive and finite")


class _ReadoutSQUID(Component):
    height = Param("Length", "Upper and lower island height", default="84um")

    def make(self):
        squid = device(
            self.name,
            "qubit",
            0,
            0,
            island_width=420,
            island_height=self.height * 1e6,
            junction_width=0.265,
        )
        self.add_geometry(to_shapely(squid.envelope), "base_metal", subtract=True)
        for island in squid.islands:
            self.add_geometry(to_shapely(island), "base_metal")
        for junction in squid.junctions:
            self.add_geometry(to_shapely(junction.metal), "junction")
            self.add_geometry(to_shapely(junction.patch), "patch")
        self.upper = squid.islands[0]

    def get_contact_points(self):
        return {}


class _CPW(Component):
    points = Param("List", "Unrounded centerline, micrometres", default=[])
    resonator = Param("Boolean", "Attach the qubit coupling pad", default=False)

    def make(self):
        points = [(x * 1e-6, y * 1e-6) for x, y in self.points]
        core, envelope, line = cpw_regions(points, 8e-6, 7e-6, 50e-6)
        self.length_m = sum(math.dist(a, b) for a, b in zip(line, line[1:], strict=False))
        if self.resonator:
            x, y = self.points[0]
            self.pad = box(x - 15, y - 15, x + 15, y + 15)
            core += self.pad
            envelope += self.pad.sized(7000)
        self.envelope = (envelope & box(-1500, -1500, 1500, 1500)).merged()
        self.add_geometry(to_shapely(core.merged()), "base_metal")
        self.add_geometry(to_shapely(self.envelope), "base_metal", subtract=True)
        if not self.resonator:
            for name, at, angle in (("left", points[0], 180), ("right", points[-1], 0)):
                self.add_terminal(
                    name,
                    at,
                    angle,
                    node=self.name,
                    chip=self.chip,
                    interface="electrical",
                    role="feedline",
                    impedance=50,
                )

    def get_contact_points(self):
        return {name: port.position for name, port in self.terminals.items()}


@lru_cache(maxsize=1)
def _provider(root):
    return QFoundryProvider(root)


def build_readout_cell(parameters):
    """Build the Q36 two-die local design; both feedline ports stay fixed."""
    design = Design("qsteer_readout", chip_size=(3e-3, 3e-3), pdk=_provider(pdk_root()))
    design.add_chip("carrier", design.chip_size)
    qubit = design.add_component(_ReadoutSQUID, "Q", height=parameters.island_height_um * 1e-6)
    points = resonator_points(0, 0, parameters.span_um, 65)
    start_x, start_y = points[-2]
    points[-1] = (start_x + parameters.coupling_um, start_y)
    resonator = design.add_component(_CPW, "R", chip="carrier", points=points, resonator=True)
    feed = design.add_component(_CPW, "feed", chip="carrier", points=[(-1500, 1100), (1500, 1100)])
    if not (resonator.envelope.sized(6000) & feed.envelope).is_empty():
        raise ValueError("Readout/envelope ground web below 6 um")
    if not (resonator.pad - qubit.upper).is_empty():
        raise ValueError("Readout projection misses the positive qubit island")
    return design


def geometry_result(parameters):
    design = build_readout_cell(parameters)
    context = AnalysisContext.for_layout(design)
    return CalculationResult(
        content_revision({"layout": context.revision, "check": "q36-readout-v1"}),
        context,
        {"length": Quantity(design.get_component("R").length_m, "m")},
        "edaq.layout.readout_cell",
        {
            "parameters": asdict(parameters),
            "minimum_bend_radius_um": 50,
            "minimum_ground_web_um": 6,
            "feed_ports_um": [[-1500, 1100], [1500, 1100]],
            "fabrication_released": False,
        },
    )


def circuit_result(parameters, geometry, model=ReadoutModel()):
    """Screen a zero-flux SQUID and a capacitively loaded half-wave line."""
    if geometry.evidence.get("parameters") != asdict(parameters):
        raise ValueError("Layout result belongs to another readout candidate")
    length = geometry.outputs["length"].to("m").value
    bare_fr = 299792458 / (2 * math.sqrt(model.eps_eff) * length)
    cr = 1 / (4 * model.line_ohm * bare_fr)
    lr = 1 / ((math.tau * bare_fr) ** 2 * cr)
    cc = model.feed_coupling_ff_per_um * parameters.coupling_um * 1e-15
    cqg = model.qubit_coupling_ff * 1e-15
    cq = (
        model.shunt_ff_at_84um * parameters.island_height_um / 84 + model.junction_pair_ff
    ) * 1e-15 + cqg
    transmon = CircuitModel(
        "readout_qubit",
        ("qubit",),
        (
            CircuitElement("C", 1, 0, Quantity(cq, "F")),
            CircuitElement("J", 1, 0, Quantity(model.ej_over_h_ghz, "GHz")),
        ),
        source=geometry.request_id,
    )
    spectrum = calculate_equivalent_circuit(circuit=transmon)
    fq = spectrum.outputs["f01"].to("Hz").value
    alpha = spectrum.outputs["anharmonicity"].to("Hz").value
    cr += cqg
    fr = 1 / (math.tau * math.sqrt(lr * (cr + cc)))
    g = 0.5 * cqg / math.sqrt(cq * (cr + cc)) * math.sqrt(fq * fr)
    delta = fq - fr
    if min(abs(delta), abs(delta + alpha)) <= 10 * g:
        raise CandidateRejected("Mode detuning is outside the dispersive readout model")
    chi = g * g * alpha / (delta * (delta + alpha))
    kappa_hz = (math.tau * fr * cc) ** 2 * (model.feed_ohm / 2) / ((cr + cc) * math.tau)
    evidence = {
        "geometry_request": geometry.request_id,
        "transmon_request": spectrum.request_id,
        "screen_model": asdict(model),
        "resonator_L_H": lr,
        "resonator_C_F": cr,
        "coupling_C_F": cc,
        "mode_labels": ["isolated transmon 0→1", "loaded half-wave readout"],
        "fidelity": "weak-coupling reduced circuit, uncalibrated geometry coefficients",
    }
    return CalculationResult(
        content_revision(evidence),
        geometry.context,
        {
            "f01": Quantity(fq, "Hz"),
            "fr": Quantity(fr, "Hz"),
            "chi": Quantity(chi, "Hz"),
            "alpha": Quantity(alpha, "Hz"),
            "kappa_ext_over_2pi": Quantity(kappa_hz, "Hz"),
        },
        "edaq.equivalent_circuit.readout_screen",
        evidence,
    )


def driven_result(circuit):
    """Extract external FWHM from the lossless shunt branch's complex two-port S21."""
    e = circuit.evidence
    lr, cr, cc = (e[k] for k in ("resonator_L_H", "resonator_C_F", "coupling_C_F"))
    z0 = e["screen_model"]["feed_ohm"]

    def transmitted_power(f):
        w = math.tau * f
        br, bc = w * cr - 1 / (w * lr), w * cc
        return abs(2 * (br + bc) / (2 * (br + bc) + 1j * z0 * br * bc)) ** 2

    f0 = circuit.outputs["fr"].to("Hz").value
    if transmitted_power(f0) > 1e-6:
        raise ValueError("The nominated readout mode does not produce the expected notch")

    def half(f):
        return transmitted_power(f) - 0.5

    lower, upper = brentq(half, f0 * 0.9, f0), brentq(half, f0, f0 * 1.1)
    width = upper - lower
    evidence = {
        "circuit_request": circuit.request_id,
        "ports_ohm": [z0, z0],
        "half_power_hz": [lower, upper],
        "transmitted_power": [transmitted_power(f) for f in (lower, f0, upper)],
        "fidelity": "lossless lumped two-port AC response; internal loss zero",
    }
    return CalculationResult(
        content_revision(evidence),
        circuit.context,
        {"kappa_ext_over_2pi": Quantity(width, "Hz")},
        "edaq.equivalent_circuit.readout_two_port",
        evidence,
    )


def _prepare_layout(values, parents):
    parameters = ReadoutParameters(**values)
    model = {
        "parameters": asdict(parameters),
        "pdk": _provider(pdk_root()).provenance(),
        "geometry": "q36-readout-v1",
    }
    context = AnalysisContext("qsteer_readout", content_revision(model), "QFoundry")
    return CalculationRequest("readout.layout", context, model=model)


def _evaluate_layout(req):
    result = geometry_result(ReadoutParameters(**req.model["parameters"]))
    return replace(
        result,
        request_id=req.identity,
        context=req.context,
        evidence={**result.evidence, "layout_revision": result.context.revision},
    )


def _prepare_circuit(geometry, model):
    context = replace(geometry.context, revision=geometry.evidence["layout_revision"])
    return CalculationRequest(
        "readout.circuit",
        context,
        inputs=geometry.outputs,
        model={
            "geometry_request": geometry.request_id,
            "geometry_evidence": geometry.evidence,
            "screen_model": asdict(model),
        },
    )


def _evaluate_circuit(req):
    e = req.model["geometry_evidence"]
    geometry = CalculationResult(
        req.model["geometry_request"], req.context, req.inputs, "edaq.layout.readout_cell", e
    )
    result = circuit_result(
        ReadoutParameters(**e["parameters"]), geometry, ReadoutModel(**req.model["screen_model"])
    )
    return replace(result, request_id=req.identity)


def _prepare_driven(_, parents):
    circuit = parents["circuit"]
    return CalculationRequest(
        "readout.driven",
        circuit.context,
        inputs={"fr": circuit.outputs["fr"]},
        model={"source_request": circuit.request_id, "circuit_evidence": circuit.evidence},
    )


def _evaluate_driven(req):
    circuit = CalculationResult(
        req.model["source_request"],
        req.context,
        req.inputs,
        "edaq.equivalent_circuit.readout_screen",
        req.model["circuit_evidence"],
    )
    return replace(driven_result(circuit), request_id=req.identity)


def readout_problem(*, layout_only=False, model=ReadoutModel()):
    """Use one geometry stage independently or feed it into both physical evaluations."""
    variables = {"span_um": Variable(1100, 850, 1350, "um", 1)}
    if not layout_only:
        variables.update(
            island_height_um=Variable(84, 62, 116, "um", 1),
            coupling_um=Variable(250, 125, 375, "um", 1),
        )
    layout = Stage("layout", tuple(variables), (), _prepare_layout, _evaluate_layout)
    if layout_only:
        return OptimizationProblem(
            "q36_readout_length",
            variables,
            {"layout.length": Goal(Quantity(10.5, "mm"), Quantity(0.04, "mm"))},
            (layout,),
        )
    circuit = Stage(
        "circuit",
        (),
        ("layout",),
        lambda _, p: _prepare_circuit(p["layout"], model),
        _evaluate_circuit,
    )
    driven = Stage("driven", (), ("circuit",), _prepare_driven, _evaluate_driven)
    goals = {
        "circuit.f01": Goal(Quantity(4.70, "GHz"), Quantity(0.035, "GHz")),
        "circuit.fr": Goal(Quantity(6.0, "GHz"), Quantity(0.05, "GHz")),
        "circuit.chi": Goal(Quantity(-150, "kHz"), Quantity(12, "kHz")),
        "driven.kappa_ext_over_2pi": Goal(Quantity(1.7, "MHz"), Quantity(0.1, "MHz")),
    }
    return OptimizationProblem(
        "q36_readout_joint",
        variables,
        goals,
        (layout, circuit, driven),
        version=content_revision(asdict(model)),
    )


def save_readout_candidate(run, directory):
    """Rebuild the accepted candidate and check every review layer after OASIS export."""
    import klayout.db as kdb

    from edaq.core.polygon_export import fracture_positive
    from edaq.pdk.qfoundry import DBU
    from edaq.verification import component_regions

    if run["best"] is None:
        raise ValueError("There was no feasible candidate")
    p = ReadoutParameters(**run["best"]["parameters"])
    design = build_readout_cell(p)
    context = AnalysisContext.for_layout(design)
    directory = Path(directory)
    key = run["best"]["stages"]["layout"]["key"]
    payload = json.loads((directory / "results" / (key + ".json")).read_text(encoding="utf-8"))
    if context.revision != payload["result"]["evidence"]["layout_revision"]:
        raise ValueError("Accepted geometry could not be reproduced with this PDK")
    regions = component_regions(design)
    mask = {}
    for chip, layer in (("main", 1), ("carrier", 10)):
        env, core = kdb.Region(), kdb.Region()
        for item in design.components.values():
            if item.chip == chip:
                env += regions[item.name, "base_metal", True]
                core += regions[item.name, "base_metal", False]
        mask[layer] = (env - core).merged()
    mask[2] = regions["Q", "junction", False]
    mask[4] = regions["Q", "patch", False]
    path = directory / "local-assembly.oas"
    layout = kdb.Layout()
    layout.dbu = DBU
    top = layout.create_cell("READOUT_CELL_ASSEMBLY_REVIEW")
    for layer, region in mask.items():
        top.shapes(layout.layer(layer, 0)).insert(fracture_positive(region))
    layout.write(str(path))
    read = kdb.Layout()
    read.read(str(path))
    for layer, region in mask.items():
        actual = kdb.Region(read.top_cell().begin_shapes_rec(read.layer(layer, 0))).merged()
        if not (actual ^ region).is_empty():
            raise ValueError(f"Readback differs on layer {layer}")
    recipe = {
        "parameters": asdict(p),
        "layout_revision": context.revision,
        "process": context.process,
        "mask_readback": True,
        "fabrication_released": False,
    }
    (directory / "local-recipe.json").write_text(
        json.dumps(recipe, indent=2) + "\n", encoding="utf-8"
    )
    return recipe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--layout-only", action="store_true")
    parser.add_argument("--trials", type=int, default=25)
    parser.add_argument("--qsteer-model", help="Hosted model ID for the original QSteer client")
    args = parser.parse_args()
    strategy = coordinate_search
    if args.qsteer_model:
        from experiments.qdo_comparison.common.llm_client import chat

        strategy = QSteerStrategy(chat, model=args.qsteer_model)
    run = run_optimization(
        readout_problem(layout_only=args.layout_only),
        strategy,
        max_trials=args.trials,
        directory=args.directory,
    )
    if run["best"]:
        save_readout_candidate(run, args.directory)
    print(
        json.dumps(
            {"status": run["status"], "best": run["best"]["parameters"] if run["best"] else None}
        )
    )


if __name__ == "__main__":
    # Layout snapshots include each component's fully qualified class name.
    # Use the same names when running the CLI and when rebuilding via Python.
    from examples.qsteer_readout import main as run_cli

    run_cli()
