"""First-order Josephson energy participation postprocessing."""

import math

import numpy as np

from edaq.interfaces.analysis import CalculationResult, Quantity, content_revision

_PLANCK = 6.62607015e-34
_ELEMENTARY_CHARGE = 1.602176634e-19
_REDUCED_FLUX_QUANTUM = _PLANCK / (4 * math.pi * _ELEMENTARY_CHARGE)


def quantize_josephson(result: CalculationResult, junction_ports: tuple[str, ...]):
    """Compute dressed frequencies and signed Kerr shifts from a junction EPR result.

    Choose only the inductive ports that model Josephson junctions in the
    linearized eigenproblem. The result uses the first-order quartic,
    number-conserving Hamiltonian. All frequencies and shifts are in Hz.
    """
    if result.evidence.get("study") != "eigenmode" or not junction_ports:
        raise ValueError("Josephson quantization requires eigenmodes and junction port names")
    if len(set(junction_ports)) != len(junction_ports):
        raise ValueError("Specify each Josephson junction port once")
    indices = {name: index for index, name in result.evidence.get("inductive_ports", {}).items()}
    inductance = result.evidence.get("port_inductances_h", {})
    if any(name not in indices or name not in inductance for name in junction_ports):
        raise ValueError("Every junction must have native EPR and an inductance in the study")
    modes = sorted(
        int(key.split(".")[1])
        for key in result.outputs
        if key.startswith("mode.") and key.endswith(".frequency")
    )
    if not modes:
        raise ValueError("Josephson quantization requires at least one solved eigenmode")
    f = np.array([result.outputs[f"mode.{mode}.frequency"].to("Hz").value for mode in modes])
    try:
        p = np.array(
            [
                [
                    result.outputs[f"mode.{mode}.port.{indices[name]}.participation"]
                    .to("dimensionless")
                    .value
                    for name in junction_ports
                ]
                for mode in modes
            ]
        )
    except KeyError as exc:
        raise ValueError("The solver result is missing a junction participation") from exc
    lj = np.array([inductance[name] for name in junction_ports], dtype=float)
    if (
        not np.all(np.isfinite(lj))
        or np.any(lj <= 0)
        or np.any(f <= 0)
        or np.any(p < 0)
        or np.any(p > 1.0 + 1e-6)
    ):
        raise ValueError("Invalid eigenfrequency, junction inductance or participation")
    ej = _REDUCED_FLUX_QUANTUM**2 / (_PLANCK * lj)
    weighted = f[:, None] * p
    chi = (weighted / (4 * ej)) @ weighted.T
    shifts = -chi.sum(axis=1) / 2
    outputs = {}
    for i, mode in enumerate(modes):
        outputs[f"mode.{mode}.dressed_frequency"] = Quantity(float(f[i] + shifts[i]), "Hz")
        outputs[f"mode.{mode}.vacuum_shift"] = Quantity(float(shifts[i]), "Hz")
        outputs[f"mode.{mode}.anharmonicity"] = Quantity(float(-chi[i, i] / 2), "Hz")
        for j, other in enumerate(modes):
            if other != mode:
                outputs[f"mode.{mode}.cross_kerr.{other}"] = Quantity(float(-chi[i, j]), "Hz")
    return CalculationResult(
        content_revision({"eigenmode_request": result.request_id, "junctions": junction_ports}),
        result.context,
        outputs,
        result.backend,
        {
            "approximation": "first_order_quartic",
            "junction_ports": list(junction_ports),
            "josephson_energy_hz": dict(zip(junction_ports, map(float, ej), strict=True)),
            "source_study": result.evidence.get("directory"),
            "source_request_id": result.request_id,
        },
    )
