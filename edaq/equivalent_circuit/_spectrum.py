"""Low-energy spectra in GHz, using exact SI defining constants."""

import math

import numpy as np

from edaq.interfaces.analysis import Quantity

_E = 1.602176634e-19
_H = 6.62607015e-34


def matrices(model):
    size = len(model.node_names)
    cap = np.zeros((size, size))
    stiffness = np.zeros_like(cap)
    inductors = []
    for branch in model.elements:
        vector = np.zeros(size)
        if branch.u:
            vector[branch.u - 1] = 1
        if branch.v:
            vector[branch.v - 1] = -1
        if branch.kind == "C":
            cap += np.outer(vector, vector) * branch.value.value
        elif branch.kind == "L":
            stiffness += np.outer(vector, vector) / branch.value.value
            inductors.append(vector)
    try:
        factor = np.linalg.cholesky(cap)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Ground-reduced capacitance must be positive definite") from exc
    return cap, factor, stiffness, inductors


def integer(options, key, default, minimum=1):
    value = options.pop(key, default)
    if type(value) is not int or value < minimum:
        raise ValueError(f"{key} must be an integer >= {minimum}")
    return value


def check_options(options):
    if options:
        raise ValueError(f"Unknown or inapplicable circuit options: {sorted(options)}")


def junction_amplitude(junctions):
    # Reversing a branch reverses its phase bias relative to the node coordinate.
    return sum(
        b.value.value * np.exp(2j * np.pi * math.remainder(b.flux, 1) * (1 if b.u else -1))
        for b in junctions
    )


def local_hamiltonian(ec, el, ej, offset_charge, cutoff):
    if el:
        lower = np.diag(np.sqrt(np.arange(1, cutoff)), 1)
        phase, vectors = np.linalg.eigh((2 * ec / el) ** 0.25 * (lower + lower.T))
        potential = (vectors * np.real(ej * np.exp(1j * phase))) @ vectors.T
        diagonal = np.sqrt(8 * ec * el) * (np.arange(cutoff) + 0.5)
        charge = 1j * (el / (32 * ec)) ** 0.25 * (lower.T - lower)
        return np.diag(diagonal) - potential, charge
    n = np.arange(-cutoff, cutoff + 1) - math.remainder(offset_charge, 1)
    hops = np.diag(np.full(len(n) - 1, -abs(ej) / 2), 1)
    return np.diag(4 * ec * n**2) + hops + hops.T, np.diag(n)


def spectrum(model, settings):
    options = dict(settings)
    levels = integer(options, "levels", 6, 2)
    cap, factor, stiffness, inductors = matrices(model)
    junctions = [b for b in model.elements if b.kind == "J"]
    outputs = {}
    if not junctions:
        check_options(options)
        if not inductors:
            raise ValueError("An oscillator needs inductive or Josephson restoring energy")
        transformed = np.linalg.solve(factor, stiffness)
        omega2 = np.linalg.eigvalsh(np.linalg.solve(factor, transformed.T))
        count = np.linalg.matrix_rank(inductors)
        modes = np.sqrt(omega2[-count:]) / (2 * np.pi * 1e9)
        if not np.all(np.isfinite(modes)) or np.min(modes) <= 0:
            raise ValueError("Unable to resolve positive LC mode frequencies")
        energies: np.ndarray = np.zeros(1)
        for i, frequency in enumerate(modes, 1):
            outputs[f"mode.{i}"] = Quantity(float(frequency), "GHz")
            # The lowest k states of a sum need at most k levels from each factor.
            energies = np.sort((energies[:, None] + frequency * np.arange(levels)).ravel())[:levels]
        evidence = {
            "method": "generalized_lc_modes",
            "dynamic_modes": int(count),
            "cyclic_modes_removed": int(len(cap) - count),
        }
    elif len(cap) == 1:
        cutoff = integer(options, "cutoff", 80 if inductors else 24, 2)
        check_options(options)
        ec = _E**2 / (2 * cap[0, 0] * _H * 1e9)
        el = (_H / (4 * np.pi * _E)) ** 2 * stiffness[0, 0] / (_H * 1e9)
        method = "oscillator_complete_cosine" if el else "charge_complete_cosine"
        dimension = cutoff if el else 2 * cutoff + 1
        hamiltonian, _ = local_hamiltonian(
            ec, el, junction_amplitude(junctions), model.offset_charge, cutoff
        )
        if levels > dimension:
            raise ValueError("Increase cutoff to retain the requested energy levels")
        energies = np.linalg.eigvalsh(hamiltonian)[:levels]
        evidence = {"method": method, "basis_dimension": dimension, "cutoff": cutoff}
    else:
        from ._qsc import product_spectrum

        energies, evidence = product_spectrum(model, options, levels)
    gaps = np.asarray(energies) - energies[0]
    outputs.update({f"level.{i}": Quantity(float(v), "GHz") for i, v in enumerate(gaps)})
    if len(cap) == 1 or evidence.get("dynamic_modes") == 1:
        outputs["f01"] = outputs["level.1"]
        if levels >= 3:
            outputs["anharmonicity"] = Quantity(float(gaps[2] - 2 * gaps[1]), "GHz")
    return outputs, evidence
