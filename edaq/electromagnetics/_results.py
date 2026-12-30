"""Normalize frequency-domain results from native solver outputs."""

import numpy as np

from edaq.interfaces.analysis import Quantity


def _network(study, frequencies, scattering, ports, *, references=None):
    frequencies = np.asarray(frequencies)
    scattering = np.asarray(scattering)
    n = len(ports)
    if (
        frequencies.shape != (len(study.frequencies_hz),)
        or not np.allclose(frequencies, study.frequencies_hz, rtol=1e-8, atol=1e-3)
        or scattering.shape != (len(frequencies), n, n)
        or not np.all(np.isfinite(scattering))
    ):
        raise RuntimeError("Solver returned incomplete or mismatched S-parameter sweep data")
    outputs: dict[str, Quantity] = {}
    if references is None:
        references = np.tile([p.resistance_ohm for p in ports], (len(frequencies), 1))
    if np.shape(references) != (len(frequencies), n):
        raise RuntimeError("Solver reference impedances do not match the scattering matrix")
    identity = np.eye(n)
    samples = zip(frequencies, scattering, references, strict=True)
    for index, (frequency, s, z0) in enumerate(samples, 1):
        prefix = f"point.{index}"
        outputs[f"{prefix}.frequency"] = Quantity(float(frequency), "Hz")
        matrices = [("S", s, "dimensionless")]
        if np.all(np.isfinite(z0)) and np.all(np.real(z0) > 0) and np.allclose(np.imag(z0), 0):
            reference = np.diag(np.sqrt(np.real(z0)))
            inv_reference = np.diag(1 / np.diag(reference))
            for name, sign, impedance, unit in (
                ("Z", -1, reference, "ohm"),
                ("Y", 1, inv_reference, "siemens"),
            ):
                denominator = identity + sign * s
                if np.linalg.cond(denominator) < 1 / np.finfo(float).eps:
                    matrix = (
                        impedance @ np.linalg.solve(denominator, identity - sign * s) @ impedance
                    )
                    matrices.append((name, matrix, unit))
        for name, matrix, unit in matrices:
            for (i, j), value in np.ndenumerate(matrix):
                for part in ("real", "imag"):
                    outputs[f"{prefix}.{name}.{i + 1}.{j + 1}.{part}"] = Quantity(
                        float(getattr(value, part)), unit
                    )
    return outputs
