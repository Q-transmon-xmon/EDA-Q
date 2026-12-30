import numpy as np
import pytest

from edaq.electromagnetics import QEMNetPredictor
from edaq.equivalent_circuit import ParallelCZEvaluation, ParallelCZMetrics
from edaq.interfaces.analysis import AnalysisContext, CalculationResult, Quantity
from edaq.optimization import InverseDesignModel, optimize_parallel_cz


def test_qemnet_maps_cartesian_channels_to_receive_and_excite_axes():
    torch = pytest.importorskip("torch")
    predictor = QEMNetPredictor.__new__(QEMNetPredictor)
    predictor._torch = torch
    predictor._bounds = dict.fromkeys(predictor.feature_names, (0.5, 1.5))
    channels = torch.tensor([[1, 2, 3, 4, 5, 6, 7, 8]], dtype=torch.float32)
    predictor._models = [(lambda _: channels, 0, 1, 0, 1)]
    predictor._hashes = ("fixture",)
    parameters = dict.fromkeys(predictor.feature_names, 1.0)
    parameters["Lj"] = Quantity(2.0, "nH")

    result = predictor.predict(parameters, frequency_hz=[5e9])

    assert result.ports == ("LP1.tie", "LP2.tie")
    np.testing.assert_array_equal(result.scattering, [[[1 + 2j, 5 + 6j], [3 + 4j, 7 + 8j]]])
    assert result.extrapolated_features == ("Lj",)


def test_a9_quantization_reads_solver_labels_and_checks_reciprocity():
    pytest.importorskip("scipy")
    pytest.importorskip("torch")
    inverse_design = InverseDesignModel()
    nodes = ("x1", "r1", "x2", "r2")
    electrodes = {node: f"conductor_{i}" for i, node in enumerate(nodes, 1)}
    permutation = [2, 0, 3, 1]
    labels = tuple(electrodes[nodes[i]] for i in permutation)
    matrix = np.array([[114, -6, -2, 0], [-6, 92, 0, 0], [-2, 0, 95, -3], [0, 0, -3, 64.0]])
    expected = inverse_design.quantize_capacitance(nodes, matrix)
    solver_matrix = matrix[np.ix_(permutation, permutation)]
    solver_matrix[0, 1] -= 0.0001
    solver_matrix[1, 0] += 0.0001
    outputs = {
        f"C.{i}.{j}": Quantity(value * 1e-15, "F")
        for i, row in enumerate(solver_matrix, 1)
        for j, value in enumerate(row, 1)
    }
    result = CalculationResult(
        "a9",
        AnalysisContext("a9", "fixture", "reference"),
        outputs,
        "solver",
        {"conductors": labels},
    )

    quantized = inverse_design.quantize_em_result(result, electrodes)

    assert [value.value for value in quantized.observables.values()] == pytest.approx(
        [value.value for value in expected.observables.values()], abs=1e-10
    )
    outputs["C.1.2"] = Quantity(-2.1, "fF")
    with pytest.raises(ValueError, match="reciprocity"):
        inverse_design.quantize_em_result(result, electrodes)


def test_parallel_cz_refines_the_command_within_its_budget():
    pytest.importorskip("scipy")

    class Model:
        baseline = ParallelCZMetrics(1.0, 0.0, 0.92, 0.03)
        reference_waveforms = {"seed": (0.0, 0.006, 0.0)}

        def __init__(self):
            self.commands = []

        def evaluate(self, knots):
            self.commands.append(knots)
            kappa = abs(knots[1] - 0.00606)
            return ParallelCZEvaluation(
                ParallelCZMetrics(kappa, 0.0, 0.96 - kappa, kappa), (), (), True
            )

    model = Model()
    result = optimize_parallel_cz(model=model, include_noise=False, refinement_evaluations=2)

    assert len(model.commands) <= 3
    assert result.knots == pytest.approx((0.0, 0.00606, 0.0))
    assert result.evaluation.design.fidelity > result.candidates["seed"].design.fidelity
