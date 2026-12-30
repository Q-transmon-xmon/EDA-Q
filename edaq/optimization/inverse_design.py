"""Target-driven inverse design of the A9 two-transmon cell."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from math import pi
from pathlib import Path

import numpy as np
from shapely.affinity import scale
from shapely.errors import GEOSException
from shapely.geometry.base import BaseGeometry

from edaq.core import Component, Design
from edaq.equivalent_circuit._spectrum import local_hamiltonian
from edaq.interfaces.analysis import BackendUnavailable, CalculationResult, Quantity

from . import _inverse_geometry, _inverse_selection

_ASSETS = Path(__file__).with_name("_inverse_models")


@dataclass(frozen=True)
class InverseDesignCandidate:
    """One CAD-checked proposal with unit-bearing parameters and predictions."""

    index: int
    parameters: dict[str, Quantity]
    prediction: dict[str, Quantity]
    crosscheck_prediction: dict[str, Quantity]


@dataclass(frozen=True)
class InverseDesignResult:
    """A diverse trio or an empty result if no valid trio was found."""

    candidates: tuple[InverseDesignCandidate, ...]
    status: str
    max_primary_residual: float | None
    minimum_normalized_distance: float
    cad_checked: int
    model_sha256: str


@dataclass(frozen=True)
class InverseDesignQuantization:
    """Bare A9 circuit estimates calculated from a Maxwell matrix."""

    observables: dict[str, Quantity]
    readout_frequencies: tuple[Quantity, Quantity]
    circuit_version: str


class _A9Electrode(Component):
    def make(self):
        polygon = self.design.metadata["a9_electrodes"][self.name]
        self.add_geometry(polygon, "base_metal")

    def get_contact_points(self):
        return {}


class InverseDesignModel:
    """Reuse the A9 N646 conditional flow and its two forward predictors."""

    def __init__(self):
        try:
            import torch
            from scipy.spatial.distance import cdist

            from ._inverse_flow import ConditionalRealNVP, Quadratic
        except ImportError as exc:
            raise BackendUnavailable(
                "Install edaq[learned-design] to use A9 inverse design"
            ) from exc
        self._torch, self._cdist = torch, cdist
        self._contract = json.loads((_ASSETS / "contract.json").read_text(encoding="utf-8"))
        for name, expected in self._contract["hashes"].items():
            if hashlib.sha256((_ASSETS / name).read_bytes()).hexdigest() != expected:
                raise ValueError(f"A9 model checksum mismatch: {name}")
        model_name = "N646_seed11_step0600.pt"
        self._hash = self._contract["hashes"][model_name]
        state = torch.load(_ASSETS / model_name, map_location="cpu", weights_only=True)
        config = state.get("architecture_config", {})
        self._flow = ConditionalRealNVP(
            blocks=config.get("blocks", 6), width=config.get("width", 64)
        )
        self._flow.load_state_dict(state["model"])
        self._flow.eval()
        scaler = json.loads((_ASSETS / "N646_condition_scaler.json").read_text(encoding="utf-8"))
        self._mean, self._std = np.array(scaler["mean"]), np.array(scaler["std"])
        if not np.array_equal(self._mean, state["mean"]) or not np.array_equal(
            self._std, state["std"]
        ):
            raise ValueError("A9 condition scaler does not match the checkpoint")
        self._circuit = json.loads((_ASSETS / "circuit.json").read_text(encoding="utf-8"))
        self._metric_names = tuple(self._contract["metrics"])
        self._conditions = [self._metric_names.index(name) for name in scaler["conditions"]]
        geometry = self._contract["geometry"]
        self._geometry_names = tuple(geometry["names"])
        self._low, self._high = np.array(geometry["low"]), np.array(geometry["high"])
        state = torch.load(_ASSETS / "S_loss.pt", map_location="cpu", weights_only=True)
        self._quadratic = Quadratic(state["center"], state["beta"], state["ymean"])
        self._quadratic.load_state_dict(state)
        self._quadratic.eval()
        with np.load(_ASSETS / "S_check.npz", allow_pickle=False) as rbf:
            self._rbf = {name: rbf[name] for name in rbf.files}

    def design(
        self,
        targets: Mapping[str, float | Quantity],
        *,
        candidates=4096,
        seed=2026120201,
        excluded_geometries=(),
    ):
        """Sample and rank a diverse CAD-checked trio of geometries.

        Targets use the contract names f1_GHz, f2_GHz, alpha1_MHz,
        alpha2_MHz, g12_MHz, gr1_MHz and gr2_MHz. Plain numbers follow
        the units in each name. An unsuccessful predicted target match is
        reported explicitly, even if three valid geometries are returned.
        Input exclusions are mappings of geometry names to micrometres or Quantity.
        """
        if targets.keys() != set(self._metric_names):
            raise ValueError(f"A9 requires exactly {', '.join(self._metric_names)}")
        if type(candidates) is not int or candidates < 3:
            raise ValueError("At least three candidate draws are required")
        units = tuple(name.rsplit("_", 1)[1] for name in self._metric_names)
        quantities = [targets[name] for name in self._metric_names]
        target = np.array(
            [
                (value.to(unit).value if isinstance(value, Quantity) else float(value))
                for value, unit in zip(quantities, units, strict=True)
            ]
        )
        if not np.isfinite(target).all() or np.any(target[:2] <= 0) or np.any(target[2:4] >= 0):
            raise ValueError("A9 requires positive qubit frequencies and negative anharmonicities")
        rng = np.random.default_rng(seed)
        latent = rng.normal(size=(candidates, len(self._geometry_names))).astype(np.float32)
        torch = self._torch
        with torch.inference_mode():
            condition = torch.as_tensor(
                (target[self._conditions] - self._mean) / self._std, dtype=torch.float32
            )
            chunks = []
            for start in range(0, candidates, 256):
                draws = torch.from_numpy(latent[start : start + 256])
                unit, _ = self._flow.inverse(draws, condition.expand(len(draws), -1))
                chunks.append(unit)
            draws = torch.cat(chunks)
            unit = draws.numpy().astype(float)
            prediction = self._quadratic(draws).numpy()
        span = self._high - self._low
        physical = self._low + span * unit
        exclusions = _inverse_selection.exclusions(
            physical,
            self._low + span * self._rbf["u"],
            [self._dimensions(record) for record in excluded_geometries],
        )

        def check(row):
            if not ((row > self._low) & (row < self._high)).all():
                return 0
            try:
                self.build_geometry(dict(zip(self._geometry_names, row, strict=True)))
            except (ValueError, GEOSException):
                return 0
            return 1

        selection = _inverse_selection.select(unit, physical, prediction, target, exclusions, check)
        indices = selection["indices"]
        rbf = self._rbf
        verification = (
            np.exp(-self._cdist(unit[indices], rbf["u"], "sqeuclidean") / (2 * rbf["length"] ** 2))
            @ rbf["coefficients"]
            + rbf["ymean"]
        )
        proposals = tuple(
            InverseDesignCandidate(
                index,
                dict(
                    zip(
                        self._geometry_names,
                        (Quantity(float(v), "um") for v in physical[index]),
                        strict=True,
                    )
                ),
                self._observables(prediction[index], units),
                self._observables(crosscheck, units),
            )
            for index, crosscheck in zip(indices, verification, strict=True)
        )
        return InverseDesignResult(
            proposals,
            selection["kind"],
            selection["max_primary_residual"],
            selection["D3"],
            selection["CAD_checked"],
            self._hash,
        )

    def _observables(self, values, units):
        return {
            name: Quantity(float(value), unit)
            for name, value, unit in zip(self._metric_names, values, units, strict=True)
        }

    def _dimensions(self, parameters):
        if parameters.keys() != set(self._geometry_names):
            raise ValueError(f"A9 geometry requires exactly {', '.join(self._geometry_names)}")
        return np.array(
            [
                (
                    parameters[name].to("um").value
                    if isinstance(parameters[name], Quantity)
                    else float(parameters[name])
                )
                for name in self._geometry_names
            ]
        )

    def build_geometry(self, parameters: Mapping[str, float | Quantity]) -> dict[str, BaseGeometry]:
        """Return the x1/r1/x2/r2 conductors and ground polygons in micrometres."""
        dimensions = self._dimensions(parameters)
        if not ((dimensions > self._low) & (dimensions < self._high)).all():
            raise ValueError("Geometry lies outside the open A9 design domain")
        signals, ground, _ = _inverse_geometry.build(
            dict(zip(self._geometry_names, dimensions, strict=True)),
            self._contract["qubit"],
            self._contract["idc"],
        )
        return {**signals, "ground": ground}

    def build_capacitance_study(
        self,
        parameters: Mapping[str, float | Quantity],
        *,
        substrate_permittivity: float,
        substrate_thickness_m: float,
        study_options: Mapping | None = None,
    ):
        """Return a Design, an electrostatic EMStudy and the electrode-to-solver label map.

        The caller supplies the substrate and may specify mesh/solver settings.
        The returned design and study must be used together with that label map.
        """
        from edaq.electromagnetics import EMStudy, make_em_request
        from edaq.electromagnetics._scene import _scene
        from edaq.pdk.providers import ReferenceTestProvider

        if not np.isfinite(substrate_thickness_m) or substrate_thickness_m <= 0:
            raise ValueError("A9 substrate thickness must be positive and finite")
        source = self.build_geometry(parameters)
        electrodes = {
            name: scale(shape, xfact=1e-6, yfact=1e-6, origin=(0, 0))
            for name, shape in source.items()
        }
        ground = electrodes["ground"]
        x0, y0, x1, y1 = ground.bounds
        size = (2 * max(-x0, x1), 2 * max(-y0, y1))
        design = Design(
            "a9_cell",
            chip_size=size,
            pdk=ReferenceTestProvider(),
            metadata={"a9_electrodes": electrodes},
        )
        design.chips["main"]["thickness"] = substrate_thickness_m
        for name in electrodes:
            design.add_component(_A9Electrode, name)
        ground_point = ground.representative_point()
        study = EMStudy(
            "capacitance",
            ground_plane=False,
            substrate_permittivity=substrate_permittivity,
            ground_points_m=((ground_point.x, ground_point.y),),
            **dict(study_options or {}),
        )
        scene = _scene(make_em_request(design, study))
        labels = {}
        for name in self._circuit["active_nodes"]:
            point = electrodes[name].representative_point()
            matches = [key for key, mask in scene.conductors.items() if mask.covers(point)]
            if len(matches) != 1 or matches[0] in scene.grounds:
                raise ValueError(f"Cannot identify isolated A9 electrode {name}")
            labels[name] = matches[0]
        if len(set(labels.values())) != len(labels):
            raise ValueError("A9 electrodes are shorted")
        return design, study, labels

    def quantize_em_result(
        self,
        result: CalculationResult,
        electrodes: Mapping[str, str],
        *,
        reciprocity_rtol: float = 1e-3,
    ) -> InverseDesignQuantization:
        """Extract a labelled Maxwell matrix from an EDA-Q electrostatic result.

        Average reciprocal entries when their difference passes the relative
        tolerance with a 1e-6 fF absolute floor for small couplings.
        """
        if not np.isfinite(reciprocity_rtol) or not 0 <= reciprocity_rtol < 1:
            raise ValueError("A9 reciprocity tolerance must be in [0, 1)")
        labels = tuple(result.evidence.get("conductors", ()))
        nodes = self._circuit["active_nodes"]
        if (
            set(electrodes) != set(nodes)
            or len(set(electrodes.values())) != len(nodes)
            or not set(electrodes.values()).issubset(labels)
            or len(set(labels)) != len(labels)
        ):
            raise ValueError("A9 requires a distinct solver conductor for each active electrode")
        indices = [labels.index(electrodes[node]) + 1 for node in nodes]
        matrix = np.array(
            [
                [result.outputs[f"C.{row}.{col}"].to("fF").value for col in indices]
                for row in indices
            ]
        )
        allowed = 1e-6 + reciprocity_rtol * np.maximum(np.abs(matrix), np.abs(matrix.T))
        if not np.isfinite(matrix).all() or np.any(np.abs(matrix - matrix.T) > allowed):
            raise ValueError("A9 solver capacitance matrix fails the reciprocity tolerance")
        return self.quantize_capacitance(nodes, (matrix + matrix.T) / 2)

    def quantize_capacitance(self, labels, matrix_ff) -> InverseDesignQuantization:
        """Quantize a voltage-fixed-ground Maxwell matrix in femtofarads.

        Labels x1/r1/x2/r2 identify the two transmons and two readout
        electrodes. Apply the fixed A9 inductances and external capacitors once.
        """
        from scipy.constants import elementary_charge as charge
        from scipy.constants import h, hbar

        labels = tuple(labels)
        nodes = self._circuit["active_nodes"]
        matrix = np.asarray(matrix_ff, dtype=float)
        if (
            matrix.shape != (len(labels), len(labels))
            or len(set(labels)) != len(labels)
            or not set(nodes).issubset(labels)
            or not np.isfinite(matrix).all()
            or not np.allclose(matrix, matrix.T, rtol=1e-10, atol=1e-10)
        ):
            raise ValueError("A9 requires a finite, symmetric Maxwell matrix and all active labels")
        idx = [labels.index(node) for node in nodes]
        loaded = matrix[np.ix_(idx, idx)]
        qubits, readouts = [0, 2], [1, 3]
        fixed = self._circuit["fixed"]
        loaded[qubits, qubits] += fixed["Cj_fF"]
        loaded[readouts, readouts] += fixed["external_C_fF"]
        if np.linalg.eigvalsh(loaded).min() <= 0:
            raise ValueError("A9 loaded active capacitance must be positive definite")
        inverse = np.linalg.inv(loaded * 1e-15)
        diagonal = inverse.diagonal()
        ec = charge**2 * diagonal[qubits] / (2 * h * 1e9)
        ej = (hbar / (2 * charge)) ** 2 / (np.array(fixed["LJ_nH"]) * 1e-9 * h * 1e9)
        freqs, alpha, n01 = [], [], []
        for ej_value, ec_value, offset in zip(ej, ec, fixed["ng"], strict=True):
            matrix, operator = local_hamiltonian(ec_value, 0, ej_value, offset, 40)
            levels, vectors = np.linalg.eigh(matrix)
            freqs.append(levels[1] - levels[0])
            alpha.append((levels[2] - 2 * levels[1] + levels[0]) * 1e3)
            n01.append(abs(vectors[:, 0] @ operator @ vectors[:, 1]))
        omega = np.sqrt(diagonal[readouts] / (np.array(fixed["external_L_nH"]) * 1e-9))
        zero_point_charge = np.sqrt(hbar * omega / (2 * diagonal[readouts]))
        coupling = (2 * charge) ** 2 * inverse[0, 2] * np.prod(n01) / (h * 1e6)
        readout_coupling = (
            inverse[qubits, readouts] * (2 * charge) * n01 * zero_point_charge / (h * 1e6)
        )
        units = tuple(name.rsplit("_", 1)[1] for name in self._metric_names)
        outputs = self._observables([*freqs, *alpha, coupling, *readout_coupling], units)
        f1, f2 = (Quantity(float(w / (2 * pi * 1e9)), "GHz") for w in omega)
        return InverseDesignQuantization(
            outputs,
            (f1, f2),
            self._circuit["version"],
        )
