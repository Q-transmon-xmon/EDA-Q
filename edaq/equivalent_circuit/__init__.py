"""Unit-aware equivalent circuit calculations for components and topological designs."""

from dataclasses import asdict, dataclass

from edaq.interfaces.analysis import (
    AnalysisContext,
    CalculationRequest,
    CalculationResult,
    CalculationService,
    Quantity,
    content_revision,
    topology_snapshot,
)

from ._qsc import labelled
from ._spectrum import spectrum
from .coherence import LossChannel, calculate_coherence
from .model import CircuitElement, CircuitModel
from .parallel_cz import ParallelCZEvaluation, ParallelCZMetrics, ParallelCZModel


@dataclass(frozen=True)
class CircuitQuery:
    """QSuperCircuit observables and tolerances on one-based physical node IDs."""

    qubits: tuple[int, ...]
    outputs: tuple
    tolerances: dict

    @classmethod
    def network(cls, qubits, *, tier="main", drive=None):
        """Request frequencies, anharmonicities and pairwise ZZ. drive=(target, spectator, port)."""
        try:
            from qsupercircuit.queries import (
                Tolerance,
                drive_outputs,
                energy_tolerances,
                network_outputs,
            )
        except ImportError as exc:
            from edaq.interfaces.analysis import BackendUnavailable

            raise BackendUnavailable("Install QSuperCircuit for labelled circuit queries") from exc
        nodes = tuple(qubits)
        outputs = network_outputs(nodes)
        tolerances = energy_tolerances(tier)
        if drive is not None:
            outputs += drive_outputs(*drive)
            tolerances["transition_strength"] = Tolerance(1e-6, "dimensionless", 0.01)
        return cls(nodes, outputs, tolerances)

    def _snapshot(self):
        return {
            "qubits": self.qubits,
            "outputs": [{"kind": o.kind, "fields": asdict(o)} for o in self.outputs],
            "tolerances": {k: asdict(v) for k, v in self.tolerances.items()},
        }


class CircuitBackend:
    """Evaluate a physical circuit snapshot using its requested study."""

    name = "edaq.equivalent_circuit"
    operations = frozenset({"equivalent_circuit.solve"})

    def evaluate(self, request):
        if request.inputs or "circuit" not in request.model:
            raise ValueError(
                "Supply circuit= with unit-bearing physical branches to the circuit backend"
            )
        data = dict(request.model["circuit"])
        data["elements"] = tuple(
            CircuitElement(**{**b, "value": Quantity(**b["value"])}) for b in data["elements"]
        )
        circuit = CircuitModel(**data)
        if "query" in request.model:
            outputs, evidence = labelled(circuit, request.model["query"], request.options)
        else:
            outputs, evidence = spectrum(circuit, request.options)
        return CalculationResult(
            request.identity,
            request.context,
            outputs,
            self.name,
            {"node_names": circuit.node_names, "source": circuit.source, **evidence},
        )


def calculate_equivalent_circuit(
    topology=None, *, circuit=None, query=None, pdk=None, service=None, inputs=None, options=None
):
    """Solve a physical circuit, optionally binding a topology and PDK to the revision.

    Spectrum levels are relative to the ground state in GHz. Use a CircuitQuery
    for dressed, node-labelled quantities. Custom services may consume topology alone.
    """
    model = {}
    if topology is not None:
        topology.validate()
        if pdk is None:
            raise ValueError("A topology-bound request requires its PDK")
        model.update(topology_snapshot(topology, pdk))
    elif pdk is not None:
        model.update(technology=asdict(pdk.technology), provenance=pdk.provenance())
    if circuit is not None:
        if not isinstance(circuit, CircuitModel):
            raise TypeError("circuit must be a CircuitModel")
        model["circuit"] = asdict(circuit)
    elif topology is None or query is not None:
        raise ValueError("Supply a physical circuit for this calculation")
    context = AnalysisContext(
        "topology" if topology is not None else circuit.name,
        content_revision(model),
        pdk.technology.name if pdk is not None else "unspecified",
    )
    if query is not None:
        model["query"] = query._snapshot()
    request = CalculationRequest(
        "equivalent_circuit.solve", context, inputs or {}, options or {}, model=model
    )
    if service is None:
        service = CalculationService([CircuitBackend()])
    return service.evaluate(request)


__all__ = [
    "ParallelCZEvaluation",
    "ParallelCZMetrics",
    "ParallelCZModel",
    "CircuitBackend",
    "CircuitElement",
    "CircuitModel",
    "CircuitQuery",
    "LossChannel",
    "calculate_coherence",
    "calculate_equivalent_circuit",
]
