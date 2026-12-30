"""Optimize a flip-chip shunt capacitor with native electrostatics and a transmon Hamiltonian.

The square top electrode is the only floating conductor. The bottom electrode and
enclosure are grounded. The junction energy and dielectric are example inputs.
Dimensions use micrometres at the optimization boundary and metres in the model.
"""

import argparse
from dataclasses import asdict, replace
from pathlib import Path

from edaq.core import Design
from edaq.electromagnetics import (
    COMSOLBackend,
    EMDielectric,
    EMMetalLayer,
    EMService,
    EMStack,
    EMStudy,
)
from edaq.electromagnetics.study import make_em_request
from edaq.elements.shapes import Rectangle
from edaq.equivalent_circuit import CircuitBackend, CircuitElement, CircuitModel
from edaq.interfaces.analysis import AnalysisContext, CalculationRequest, Quantity, content_revision
from edaq.optimization import (
    CandidateRejected,
    Goal,
    OptimizationProblem,
    QSteerStrategy,
    Stage,
    Variable,
    candidate_sequence,
    run_optimization,
)
from edaq.pdk.providers import ReferenceTestProvider


def shunt_model(width_um):
    if not 120 <= width_um <= 300:
        raise ValueError("Island width must lie within the 120–300 um design window")
    design = Design("flip_chip_shunt", chip_size=(800e-6, 800e-6), pdk=ReferenceTestProvider())
    design.add_chip("lid", design.chip_size)
    design.add_component(Rectangle, "ground", width="400um", height="400um")
    design.add_component(
        Rectangle, "island", chip="lid", width=width_um * 1e-6, height=width_um * 1e-6
    )
    spacer = EMDielectric("spacer", (-400e-6, -400e-6, 0, 400e-6, 400e-6, 20e-6), 4.0)
    stack = EMStack(
        (spacer,),
        (EMMetalLayer("main", ("base_metal",), 0), EMMetalLayer("lid", ("base_metal",), 20e-6)),
    )
    study = EMStudy(
        "capacitance",
        stack=stack,
        ground_points_m=((0, 0, 0),),
        padding_m=200e-6,
        max_element_m=80e-6,
    )
    return design, study


def shunt_problem(service):
    """Prepare independent coarse/fine Maxwell solves and a mesh-checked transmon spectrum."""

    def prepare_mesh(mesh):
        def prepare(inputs, _parents):
            design, study = shunt_model(inputs["width"])
            return make_em_request(design, replace(study, max_element_m=mesh), backend="comsol")

        return prepare

    def prepare_spectrum(_inputs, parents):
        coarse, fine = parents["coarse"], parents["fine"]
        names = fine.evidence.get("conductors")
        if len(names or ()) != 1 or names != coarse.evidence.get("conductors"):
            raise CandidateRejected("Both meshes must resolve the same floating electrode")
        coarse_c, fine_c = (r.outputs["C.1.1"].to("F").value for r in (coarse, fine))
        if min(coarse_c, fine_c) <= 0:
            raise CandidateRejected("Ground-reduced capacitance must be positive")
        change = abs(coarse_c - fine_c) / fine_c
        if change > 0.01:
            raise CandidateRejected(f"Capacitance changed by {change:.2%} under mesh refinement")
        circuit = CircuitModel.from_capacitance_result(
            fine,
            name="shunted_transmon",
            elements=(CircuitElement("J", 1, 0, Quantity(15, "GHz")),),
        )
        model = {
            "circuit": asdict(circuit),
            "coarse_request_id": coarse.request_id,
            "fine_request_id": fine.request_id,
            "relative_mesh_change": change,
        }
        context = AnalysisContext(circuit.name, content_revision(model), fine.context.process)
        return CalculationRequest("equivalent_circuit.solve", context, model=model)

    def solve_spectrum(request):
        result = CircuitBackend().evaluate(request)
        return replace(
            result,
            evidence={
                **result.evidence,
                "mesh_request_ids": [
                    request.model["coarse_request_id"],
                    request.model["fine_request_id"],
                ],
                "relative_mesh_change": request.model["relative_mesh_change"],
            },
        )

    return OptimizationProblem(
        "flip_chip_transmon_shunt",
        {"width": Variable(180, 120, 300, "um", 1)},
        {"spectrum.f01": Goal(Quantity(5, "GHz"), Quantity(50, "MHz"))},
        (
            Stage("coarse", ("width",), (), prepare_mesh(80e-6), service.evaluate),
            Stage("fine", ("width",), (), prepare_mesh(56e-6), service.evaluate),
            Stage("spectrum", (), ("coarse", "fine"), prepare_spectrum, solve_spectrum),
        ),
        version="comsol-6.3-ej15-v2",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--resume-from", type=Path, help="Reuse validated stage results from an earlier run"
    )
    parser.add_argument("--max-trials", type=int, default=3)
    parser.add_argument(
        "--qsteer-model",
        help="Use this hosted model via the original QSteer checkout on PYTHONPATH",
    )
    args = parser.parse_args()
    service = EMService([COMSOLBackend(args.output / "comsol", version="6.3")])
    strategy = candidate_sequence([{"width": 220}, {"width": 192}])
    if args.qsteer_model:
        from experiments.qdo_comparison.common.llm_client import chat

        strategy = QSteerStrategy(chat, model=args.qsteer_model)
    result = run_optimization(
        shunt_problem(service),
        strategy,
        directory=args.output,
        max_trials=args.max_trials,
        stage_budgets={"coarse": args.max_trials, "fine": args.max_trials},
        resume_from=args.resume_from,
    )
    for trial in result["history"]:
        if trial["status"] == "evaluated":
            print(trial["parameters"], trial["metrics"]["spectrum.f01"])
        else:
            print(trial["status"], trial.get("reason"))
    print(result["status"], args.output / "run.json")


if __name__ == "__main__":
    main()
