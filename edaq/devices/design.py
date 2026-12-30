"""Functional device requests and measured/model-based candidate selection.

Coupling and optimization use explicitly registered evaluation backends, which
can delegate to equivalent-circuit or electromagnetic solvers. No estimated
coupling is inferred from a drawn gap alone.
"""

from dataclasses import asdict, dataclass

from edaq.interfaces.analysis import AnalysisContext, CalculationRequest, content_revision


@dataclass(frozen=True)
class DeviceCandidate:
    parameters: dict
    result: object
    error: float


class DeviceDesignService:
    def __init__(self, pdk, calculations):
        self.pdk = pdk
        self.calculations = calculations

    def evaluate(self, model, *, parameters, inputs=None, operation="device.characterize"):
        # Accept qualified v4 adapters or an actual native PDK catalog identifier.
        if model not in self.pdk.technology.supported_models:
            raise ValueError(f"Device model {model!r} is not supported by the selected PDK")
        context = AnalysisContext(
            model,
            content_revision(
                {
                    "model": model,
                    "parameters": parameters,
                    "technology": asdict(self.pdk.technology),
                    "pdk": self.pdk.provenance(),
                }
            ),
            self.pdk.technology.name,
        )
        request = CalculationRequest(
            operation,
            context,
            inputs or {},
            {"model": model, "parameters": dict(parameters)},
            model={
                "device": model,
                "parameters": dict(parameters),
                "technology": asdict(self.pdk.technology),
                "provenance": self.pdk.provenance(),
            },
        )
        return self.calculations.evaluate(request)

    def optimize(
        self, model, *, candidates, metric, target, inputs=None, operation="device.characterize"
    ):
        """Select from explicit candidate parameter sets using a unit-aware target.

        The returned geometry parameters are not applied implicitly to a layout.
        Regenerate geometry and re-run validation after accepting the candidate.
        """
        ranked = []
        for parameters in candidates:
            result = self.evaluate(model, parameters=parameters, inputs=inputs, operation=operation)
            if metric not in result.outputs:
                raise ValueError(f"Device evaluation returned no {metric!r} metric")
            error = abs(result.outputs[metric].to(target.unit).value - target.value)
            ranked.append(DeviceCandidate(dict(parameters), result, error))
        if not ranked:
            raise ValueError("Device optimization needs candidate parameters")
        return min(ranked, key=lambda candidate: candidate.error)
