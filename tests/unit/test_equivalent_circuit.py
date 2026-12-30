"""Analytical and independent Hamiltonian checks on the public circuit workflow."""

import math
from dataclasses import replace

import numpy as np
import pytest
from pint.errors import DimensionalityError

from edaq.equivalent_circuit import (
    CircuitElement,
    CircuitModel,
    CircuitQuery,
    LossChannel,
    calculate_coherence,
    calculate_equivalent_circuit,
)
from edaq.interfaces.analysis import AnalysisContext, CalculationResult, Quantity

ELECTRON = 1.602176634e-19
PLANCK = 6.62607015e-34


def branch(kind, u, v, value, unit, flux=0):
    return CircuitElement(kind, u, v, Quantity(value, unit), flux)


def test_coherence_budget_and_ramsey_envelope():
    circuit = CircuitModel(
        "LC", ("island",), (branch("C", 1, 0, 100, "fF"), branch("L", 1, 0, 10, "nH"))
    )
    solved = calculate_equivalent_circuit(circuit=circuit)
    omega = 2 * math.pi * solved.outputs["mode.1"].to("Hz").value
    loss = (
        LossChannel("external", "quality_factor", Quantity(1e6, "dimensionless"), 0.5),
        LossChannel("dielectric", "loss_tangent", Quantity(2e-6, "dimensionless"), 0.2),
        LossChannel.parallel_resistor(
            "shunt", resistance=Quantity(1e9, "ohm"), capacitance=Quantity(100, "fF")
        ),
    )
    expected_rate = omega * 0.5 / 1e6 + omega * 2e-6 * 0.2 + 1e4
    decay = calculate_coherence(solved, loss, frequency_key="mode.1")
    assert decay.outputs["loss_rate"].value == pytest.approx(expected_rate)
    assert decay.outputs["Q"].value == pytest.approx(omega / expected_rate)
    assert decay.outputs["T1"].value == pytest.approx(1 / expected_rate)
    assert decay.outputs["T2"].value == pytest.approx(2 / expected_rate)
    assert decay.evidence["unbounded"] == ["Tphi"]

    noise = LossChannel.one_over_f(
        "bias",
        amplitude=1e-5,
        sensitivity=Quantity(-1, "GHz"),
        low=Quantity(1, "Hz"),
        high=Quantity(100, "Hz"),
    )
    sigma = 1e4 * math.sqrt(math.log(100))
    assert noise.value.value == pytest.approx(sigma)
    pure_rate = 500.0
    mixed = calculate_coherence(
        solved,
        (*loss, noise, LossChannel("white", "dephasing", Quantity(pure_rate, "1/s"))),
        frequency_key="mode.1",
    )
    for key, rate in (("Tphi", pure_rate), ("T2", expected_rate / 2 + pure_rate)):
        time = mixed.outputs[key].value
        assert rate * time + 2 * (math.pi * sigma * time) ** 2 == pytest.approx(1)
    assert mixed.context == solved.context
    assert mixed.evidence["source_request_id"] == solved.request_id
    assert mixed.request_id != decay.request_id
    assert calculate_coherence(solved, ()).evidence["unbounded"] == ["T1", "Tphi", "T2", "Q"]
    with pytest.raises(ValueError, match="no selected frequency"):
        calculate_coherence(solved, loss, frequency_key="unknown")


def test_coupled_lc_modes_and_maxwell_source():
    cap = CalculationResult(
        "em-id",
        AnalysisContext("layout", "revision", "demo"),
        {f"C.{i}.{j}": Quantity(110 if i == j else -10, "fF") for i in (1, 2) for j in (1, 2)},
        "palace",
        {"study": "capacitance", "conductors": ["A", "B"]},
    )
    coils = tuple(branch("L", i, 0, 10, "nH") for i in (1, 2))
    circuit = CircuitModel.from_capacitance_result(cap, elements=coils)
    assert circuit.node_names == ("A", "B") and circuit.source == cap.request_id
    result = calculate_equivalent_circuit(circuit=circuit)
    for i, c in enumerate([120, 100], 1):
        assert result.outputs[f"mode.{i}"].to("Hz").value == pytest.approx(
            1 / (2 * math.pi * math.sqrt(10e-9 * c * 1e-15))
        )
    changed = CircuitModel.from_capacitance_result(
        replace(cap, request_id="updated"), elements=coils
    )
    assert calculate_equivalent_circuit(circuit=changed).request_id != result.request_id
    invalid = {**cap.outputs, "C.1.2": Quantity(-5, "fF")}
    with pytest.raises(ValueError, match="Nonreciprocal"):
        CircuitModel.from_capacitance_result(replace(cap, outputs=invalid))
    with pytest.raises(DimensionalityError):
        branch("C", 1, 0, 10, "nH")


@pytest.mark.parametrize("device", ["transmon", "fluxonium"])
def test_biased_scqubits_anchors(device):
    # QSuperCircuit results/raw/anchors-final-checks/{device}__scqubits__offset.
    if device == "transmon":
        c = CircuitModel(
            device,
            ("Q",),
            (branch("C", 0, 1, 70, "fF"), branch("J", 0, 1, 8.3472, "GHz")),
            offset_charge=0.23,
        )
        reference = [-6.269525968485645, -2.269370952521763, 1.3940237713741936, 4.654222374239959]
    else:
        inductance = (PLANCK / (4 * math.pi * ELECTRON)) ** 2 / (PLANCK * 0.46e9)
        c = CircuitModel(
            device,
            ("Q",),
            (
                branch("C", 0, 1, 5.3806, "fF"),
                branch("J", 0, 1, 10.2, "GHz", 0.31),
                branch("L", 0, 1, inductance, "H"),
            ),
        )
        reference = [-1.634549148755854, 1.5968134292224716, 10.559330472824787, 12.221189248458472]
    result = calculate_equivalent_circuit(
        circuit=c, options={"cutoff": 150 if device == "fluxonium" else 30}
    )
    assert [result.outputs[f"level.{i}"].value for i in range(4)] == pytest.approx(
        np.subtract(reference, reference[0]), abs=1e-9
    )


def test_split_junction_cancellation_and_charge_periodicity():
    c = CircuitModel(
        "squid",
        ("Q",),
        (
            branch("C", 0, 1, 70, "fF"),
            branch("J", 0, 1, 9, "GHz", 0.25),
            branch("J", 1, 0, 9, "GHz", 0.25),
        ),
        offset_charge=0.2,
    )
    result = calculate_equivalent_circuit(circuit=c)
    ec = ELECTRON**2 / (2 * 70e-15 * PLANCK * 1e9)
    assert result.outputs["f01"].value == pytest.approx(4 * ec * (0.8**2 - 0.2**2))
    assert calculate_equivalent_circuit(circuit=replace(c, offset_charge=1.2)).outputs[
        "f01"
    ].value == pytest.approx(result.outputs["f01"].value)


def test_floating_charge_sector_matches_single_island():
    pytest.importorskip("qsupercircuit")
    c = CircuitModel(
        "floating",
        ("A", "B"),
        (
            branch("C", 0, 1, 20, "fF"),
            branch("C", 0, 2, 60, "fF"),
            branch("C", 1, 2, 55, "fF"),
            branch("J", 1, 2, 8.3472, "GHz"),
        ),
    )
    grounded = CircuitModel(
        "effective", ("diff",), (branch("C", 1, 0, 70, "fF"), branch("J", 1, 0, 8.3472, "GHz"))
    )
    assert calculate_equivalent_circuit(circuit=c).outputs["f01"].value == pytest.approx(
        calculate_equivalent_circuit(circuit=grounded).outputs["f01"].value, abs=1e-10
    )
    with pytest.raises(ValueError, match="budget"):
        calculate_equivalent_circuit(circuit=c, options={"max_dimension": 2})


def test_dressed_labels_zz_and_drive_against_full_charge_basis():
    pytest.importorskip("qsupercircuit")
    from scipy.linalg import eigh
    from scipy.sparse import diags, eye, kron
    from scipy.sparse.linalg import eigsh

    c = CircuitModel(
        "pair",
        ("a", "b"),
        (
            branch("C", 0, 1, 70, "fF"),
            branch("C", 0, 2, 78, "fF"),
            branch("C", 1, 2, 2, "fF"),
            branch("J", 1, 0, 8.3472, "GHz"),
            branch("J", 2, 0, 12, "GHz"),
        ),
    )
    query = CircuitQuery.network((1, 2), drive=(1, 2, 1))
    result = calculate_equivalent_circuit(
        circuit=c, query=query, options={"primitive": 18, "max_local_dimensions": (8, 8)}
    )
    assert result.evidence["labels_valid"]
    # Independent full charge basis, assign roots via overlap with uncoupled product states.
    n = np.arange(-10, 11, dtype=float)
    eye_n = eye(len(n))
    shift = diags([np.ones(len(n) - 1)] * 2, [-1, 1])
    ec = (
        ELECTRON**2
        / (2 * PLANCK * 1e9)
        * np.linalg.inv(np.array([[72.0, -2.0], [-2.0, 80.0]]) * 1e-15)
    )
    ha = diags(4 * ec[0, 0] * n**2) - 8.3472 / 2 * shift
    hb = diags(4 * ec[1, 1] * n**2) - 12 / 2 * shift
    ham = kron(ha, eye_n) + kron(eye_n, hb) + 8 * ec[0, 1] * kron(diags(n), diags(n))
    energy, vectors = eigsh(
        ham, k=8, which="SA", tol=1e-12, v0=np.random.default_rng(21).normal(size=ham.shape[0])
    )
    _, ua = eigh(ha.toarray())
    _, ub = eigh(hb.toarray())
    roots = {
        state: np.argmax(np.abs(np.kron(ua[:, state[0]], ub[:, state[1]]) @ vectors))
        for state in [(0, 0), (1, 0), (0, 1), (1, 1), (2, 0)]
    }
    assert len(set(roots.values())) == len(roots)
    ground, a, b, both, second = (energy[i] for i in roots.values())
    obs = result.outputs
    assert obs["f:Q1"].value == pytest.approx(a - ground, abs=1e-5)
    assert obs["alpha:Q1"].value == pytest.approx(second - 2 * a + ground, abs=1e-4)
    assert obs["zz:Q1,Q2"].value == pytest.approx(both - a - b + ground, abs=1e-4)
    port = vectors[:, roots[1, 0]] @ (np.repeat(n, len(n)) * vectors[:, roots[0, 0]])
    assert obs["S:n1:ground->Q1:1"].value == pytest.approx(abs(port) ** 2, rel=2e-4)
