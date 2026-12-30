"""Electromagnetic studies of routed EDA-Q layouts."""

from edaq.interfaces.analysis import AnalysisContext, CalculationRequest, layout_snapshot

from .ansys import AnsysBackend
from .comsol import COMSOLBackend
from .palace import PalaceBackend
from .qemnet import QEMNetPredictor, QEMNetResult
from .qualification import build_em_request, qualify_em
from .quantization import quantize_josephson
from .stack import EMDielectric, EMLink, EMMetalLayer, EMStack
from .study import (
    EMFluxSurface,
    EMMeshBox,
    EMPort,
    EMRLPath,
    EMService,
    EMStudy,
    EMWavePort,
    make_em_request,
)


def simulate_electromagnetics(
    design, *, service, study=None, backend=None, inputs=None, options=None, evidence=None
):
    """Solve a physical study or dispatch a legacy layout-based calculation request."""
    if study is not None:
        if inputs is not None or options is not None:
            raise TypeError("Set physical inputs and solver options on EMStudy")
        return service.evaluate(make_em_request(design, study, backend=backend, evidence=evidence))
    if evidence is not None:
        raise TypeError("Specify an EMStudy to use physical process evidence")
    request = CalculationRequest(
        "electromagnetics.solve",
        AnalysisContext.for_layout(design),
        inputs or {},
        {**(options or {}), **({"requested_backend": backend} if backend else {})},
        model=layout_snapshot(design),
    )
    return service.evaluate(request)


def sweep_electromagnetics(cases, *, service, backend=None):
    """Solve named layout and study pairs with independent revisions and artifacts.

    Each value in ``cases`` is a routed Design and its EMStudy. Rebuild variants
    from layout projects first so component options and ports match each mask.
    """
    if not cases:
        raise ValueError("An EM sweep requires at least one named layout and study")
    requests = {
        label: make_em_request(design, study, backend=backend)
        for label, (design, study) in cases.items()
    }
    return {label: service.evaluate(request) for label, request in requests.items()}


__all__ = [
    "QEMNetPredictor",
    "QEMNetResult",
    "AnsysBackend",
    "COMSOLBackend",
    "EMDielectric",
    "EMLink",
    "EMMetalLayer",
    "EMStack",
    "EMFluxSurface",
    "EMMeshBox",
    "EMPort",
    "EMRLPath",
    "EMService",
    "EMStudy",
    "EMWavePort",
    "PalaceBackend",
    "build_em_request",
    "make_em_request",
    "qualify_em",
    "quantize_josephson",
    "simulate_electromagnetics",
    "sweep_electromagnetics",
]
