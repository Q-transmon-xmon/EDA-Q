"""Physical inputs and backend dispatch for EDA-Q electromagnetic studies."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Literal

from edaq.core.ports import Terminal
from edaq.electromagnetics.stack import EMMetalLayer, EMStack
from edaq.interfaces.analysis import (
    AnalysisContext,
    BackendUnavailable,
    CalculationRequest,
    CalculationService,
    content_revision,
    layout_snapshot,
)

_KINDS = {"eigenmode", "driven", "capacitance", "inductance", "magnetostatic", "rl"}


def _select_backend(names, requested):
    if requested is None and len(names) == 1:
        requested = next(iter(names))
    if requested not in names:
        raise BackendUnavailable(f"Available EM solvers: {tuple(names)}")
    return requested


@dataclass(frozen=True)
class EMPort:
    """Planar port sheet between signal and reference points in metres.

    The endpoints define the integration direction and the sheet width is
    measured perpendicular to that direction. R, L and C are in SI units.
    """

    name: str
    signal_m: tuple[float, float]
    reference_m: tuple[float, float]
    width_m: float
    resistance_ohm: float = 50.0
    inductance_h: float = 0.0
    capacitance_f: float = 0.0
    chip: str | None = None
    second_gap_m: tuple[tuple[float, float], tuple[float, float]] | None = None
    z_m: float | None = None

    def __post_init__(self):
        if (
            not self.name
            or (self.z_m is not None and not math.isfinite(self.z_m))
            or len(self.signal_m) != 2
            or len(self.reference_m) != 2
            or not all(math.isfinite(x) for x in (*self.signal_m, *self.reference_m))
            or math.dist(self.signal_m, self.reference_m) == 0
            or not math.isfinite(self.width_m)
            or self.width_m <= 0
        ):
            raise ValueError(
                "EM port needs a namespaced label and a finite sheet with distinct ends"
            )
        load = (self.resistance_ohm, self.inductance_h, self.capacitance_f)
        if any(not math.isfinite(v) or v < 0 for v in load) or not any(load):
            raise ValueError("EM port needs a finite nonnegative RLC load")
        if self.second_gap_m is not None:
            if len(self.second_gap_m) != 2:
                raise ValueError("A CPW port's second sheet needs two endpoints")
            a, b = self.second_gap_m
            if (
                len(a) != 2
                or len(b) != 2
                or not all(math.isfinite(v) for v in (*a, *b))
                or math.dist(a, b) == 0
            ):
                raise ValueError("A CPW port's second sheet needs distinct finite endpoints")

    @classmethod
    def from_terminals(
        cls,
        name: str,
        signal: Terminal,
        reference: Terminal,
        *,
        width_m: float | None = None,
        plane: EMMetalLayer | None = None,
    ) -> EMPort:
        """Build a resistive lumped port between two layout terminals on one chip."""
        if signal.chip != reference.chip or signal.interface != reference.interface:
            raise ValueError("EM port terminals must have compatible interfaces on one chip")
        width = width_m if width_m is not None else signal.width
        if width is None:
            raise ValueError("Pass width_m when the signal terminal has no width")
        resistance = signal.impedance if signal.impedance is not None else 50.0
        if resistance <= 0:
            raise ValueError("An EM measurement port needs positive reference impedance")
        return cls(
            name,
            _placed(signal, plane),
            _placed(reference, plane),
            width,
            resistance,
            chip=signal.chip,
            z_m=plane.z_m if plane else None,
        )

    @classmethod
    def from_cpw(
        cls, name: str, terminal: Terminal, *, length_m: float, plane: EMMetalLayer | None = None
    ) -> EMPort:
        """Span both CPW gaps at the cross section through a routed terminal."""
        if terminal.width is None or terminal.gap is None:
            raise ValueError("A CPW port needs the routed conductor width and gap")
        if not all(math.isfinite(v) and v > 0 for v in (terminal.width, terminal.gap)):
            raise ValueError("A CPW conductor width and gap must be finite and positive")
        angle = math.radians(terminal.direction)
        dx, dy = -math.sin(angle), math.cos(angle)
        x, y = _placed(terminal, plane)
        half_width = terminal.width / 2
        outside = half_width + terminal.gap
        resistance = terminal.impedance if terminal.impedance is not None else 50.0
        if resistance <= 0:
            raise ValueError("An EM measurement port needs positive reference impedance")
        return cls(
            name,
            (x + dx * half_width, y + dy * half_width),
            (x + dx * outside, y + dy * outside),
            length_m,
            resistance,
            chip=terminal.chip,
            z_m=plane.z_m if plane else None,
            second_gap_m=(
                (x - dx * half_width, y - dy * half_width),
                (x - dx * outside, y - dy * outside),
            ),
        )


def _placed(terminal, plane):
    if plane is None:
        return terminal.position
    if plane.chip != terminal.chip:
        raise ValueError("Terminal and physical plane must belong to the same chip")
    return tuple(a + b for a, b in zip(terminal.position, plane.origin_m, strict=True))


@dataclass(frozen=True)
class EMFluxSurface:
    """Planar rectangular magnetic flux integration surface with +Z normal."""

    name: str
    bounds_m: tuple[float, float, float, float]

    def __post_init__(self):
        if (
            not self.name
            or len(self.bounds_m) != 4
            or not all(math.isfinite(v) for v in self.bounds_m)
        ):
            raise ValueError("A flux surface needs a name and finite planar bounds")
        x0, y0, x1, y1 = self.bounds_m
        if x0 >= x1 or y0 >= y1:
            raise ValueError("A flux surface needs positive width and height")


@dataclass(frozen=True)
class EMRLPath:
    """Source and sink on distinct side faces of one conducting net."""

    name: str
    source_m: tuple[float, float]
    sink_m: tuple[float, float]

    def __post_init__(self):
        if (
            not self.name
            or len(self.source_m) != 2
            or len(self.sink_m) != 2
            or not all(math.isfinite(v) for v in (*self.source_m, *self.sink_m))
            or math.dist(self.source_m, self.sink_m) == 0
        ):
            raise ValueError("An RL path needs a name and distinct finite boundary points")


@dataclass(frozen=True)
class EMMeshBox:
    """Local refinement box with minimum and maximum corners in metres."""

    lower_m: tuple[float, float, float]
    upper_m: tuple[float, float, float]
    levels: int = 1

    def __post_init__(self):
        if (
            len(self.lower_m) != 3
            or len(self.upper_m) != 3
            or not all(math.isfinite(v) for v in (*self.lower_m, *self.upper_m))
            or not all(a < b for a, b in zip(self.lower_m, self.upper_m, strict=True))
            or type(self.levels) is not int
            or self.levels < 1
        ):
            raise ValueError("A mesh box needs ordered finite corners and positive levels")


@dataclass(frozen=True)
class EMWavePort:
    """Modal port on a die side with a planar signal-to-reference voltage path."""

    name: str
    side: Literal["left", "right", "bottom", "top"]
    signal_m: tuple[float, float]
    reference_m: tuple[float, float]
    mode: int = 1
    deembed_m: float = 0.0
    z_m: float | None = None

    def __post_init__(self):
        if (
            not self.name
            or self.side not in {"left", "right", "bottom", "top"}
            or (self.z_m is not None and not math.isfinite(self.z_m))
        ):
            raise ValueError("Wave port needs a name and a chip side")
        if (
            len(self.signal_m) != 2
            or len(self.reference_m) != 2
            or not all(math.isfinite(v) for v in (*self.signal_m, *self.reference_m))
            or math.dist(self.signal_m, self.reference_m) == 0
        ):
            raise ValueError("Wave port needs distinct finite voltage-path endpoints")
        if type(self.mode) is not int or self.mode < 1:
            raise ValueError("Wave port mode index must be positive")
        if not math.isfinite(self.deembed_m) or self.deembed_m < 0:
            raise ValueError("Wave port de-embedding length must be finite and nonnegative")


@dataclass(frozen=True)
class EMStudy:
    """Solver-independent study settings. Lengths use metres, frequencies Hz."""

    kind: Literal["eigenmode", "driven", "capacitance", "inductance", "magnetostatic", "rl"]
    chip: str = "main"
    layers: tuple[str, ...] = ("base_metal",)
    etch_layers: tuple[str, ...] = ()
    ground_plane: bool = True
    substrate_permittivity: float = 11.45
    loss_tangent: float = 0.0
    padding_m: float = 0.5e-3
    max_element_m: float = 0.3e-3
    min_element_m: float | None = None
    tolerance: float = 1e-6
    order: int = 2
    adaptive_passes: int = 0
    boundary: Literal["pec", "absorbing"] = "pec"
    frequencies_hz: tuple[float, ...] = ()
    target_hz: float = 5e9
    modes: int = 5
    save_fields: int = 0
    ports: tuple[EMPort, ...] = ()
    ground_points_m: tuple[tuple[float, ...], ...] = ()
    backend_options: dict = field(default_factory=dict)
    flux_surfaces: tuple[EMFluxSurface, ...] = ()
    rl_paths: tuple[EMRLPath, ...] = ()
    conductor_thickness_m: float = 100e-9
    conductor_conductivity_s_m: float = 5.8e7
    mesh_boxes: tuple[EMMeshBox, ...] = ()
    wave_ports: tuple[EMWavePort, ...] = ()
    stack: EMStack | None = None
    flux_z_m: float = 0.0

    def __post_init__(self):
        if self.kind not in _KINDS or self.boundary not in {"pec", "absorbing"}:
            raise ValueError("Unknown electromagnetic study or boundary type")
        if not self.chip or not self.layers or set(self.layers) & set(self.etch_layers):
            raise ValueError("Choose a chip and distinct conductor and etch layers")
        positive = (self.substrate_permittivity, self.padding_m, self.max_element_m, self.target_hz)
        if any(not math.isfinite(v) or v <= 0 for v in positive):
            raise ValueError("Permittivity, padding, mesh size and frequency must be positive")
        if self.min_element_m is not None and not 0 < self.min_element_m <= self.max_element_m:
            raise ValueError("Minimum element size must be positive and within the mesh size range")
        if (
            not 0 < self.tolerance < 1
            or not math.isfinite(self.loss_tangent)
            or self.loss_tangent < 0
        ):
            raise ValueError("Invalid tolerance or dielectric loss tangent")
        if any(type(n) is not int or n < 1 for n in (self.order, self.modes)) or any(
            type(n) is not int or n < 0 for n in (self.adaptive_passes, self.save_fields)
        ):
            raise ValueError("Invalid solver order, mode, pass or field count")
        if any(not isinstance(p, EMPort) for p in self.ports):
            raise TypeError("Use EMPort to declare a port")
        if self.stack is not None and not isinstance(self.stack, EMStack):
            raise TypeError("Use EMStack for multilayer or multidie geometry")
        if not math.isfinite(self.flux_z_m):
            raise ValueError("Flux evaluation height must be finite")
        if self.stack is None and any(
            p.chip is not None and p.chip != self.chip for p in self.ports
        ):
            raise ValueError("All EM ports must belong to the selected chip")
        if self.kind not in {"driven", "eigenmode"} and any(p.second_gap_m for p in self.ports):
            raise ValueError("Double-gap CPW ports are available for RF studies")
        if any(not isinstance(port, EMWavePort) for port in self.wave_ports):
            raise TypeError("Use EMWavePort to define modal excitation")
        if self.wave_ports and self.kind != "driven":
            raise ValueError("Wave ports require a driven study")
        if len({p.side for p in self.wave_ports}) != len(self.wave_ports):
            raise ValueError("Set at most one wave port per chip side")
        if self.kind == "driven" and (
            not self.frequencies_hz
            or not self.wave_ports
            and not any(
                p.resistance_ohm and not (p.inductance_h or p.capacitance_f) for p in self.ports
            )
        ):
            raise ValueError("Driven studies require a measurement port and sweep frequencies")
        if self.kind in {"inductance", "magnetostatic"} and not self.ports:
            raise ValueError("Magnetic studies require explicit current sheets")
        if any(not isinstance(surface, EMFluxSurface) for surface in self.flux_surfaces):
            raise TypeError("Use EMFluxSurface to declare a magnetic flux surface")
        if self.flux_surfaces and self.kind not in {"inductance", "magnetostatic"}:
            raise ValueError("Flux surfaces require a magnetic study")
        labels = (
            [p.name for p in self.ports]
            + [p.name for p in self.wave_ports]
            + [s.name for s in self.flux_surfaces]
        )
        if len(set(labels)) != len(labels):
            raise ValueError("EM port and flux surface names must be unique")
        if any(not isinstance(path, EMRLPath) for path in self.rl_paths):
            raise TypeError("Use EMRLPath to declare a resistance and inductance path")
        if (self.kind == "rl") != bool(self.rl_paths) or self.kind == "rl" and self.ports:
            raise ValueError("RL studies require EMRLPath sources and sinks instead of EM ports")
        if len({path.name for path in self.rl_paths}) != len(self.rl_paths):
            raise ValueError("RL path names must be unique")
        if any(
            not math.isfinite(v) or v <= 0
            for v in (self.conductor_thickness_m, self.conductor_conductivity_s_m)
        ):
            raise ValueError("Conductor thickness and conductivity must be finite and positive")
        if self.kind == "capacitance" and self.ports:
            raise ValueError("Electrostatic terminals are the ungrounded conductors")
        if any(not isinstance(box, EMMeshBox) for box in self.mesh_boxes):
            raise TypeError("Use EMMeshBox to set local mesh refinement")
        if tuple(sorted(set(self.frequencies_hz))) != tuple(self.frequencies_hz) or any(
            not math.isfinite(f) or f <= 0 for f in self.frequencies_hz
        ):
            raise ValueError("Sweep frequencies must be finite, positive and strictly increasing")
        if any(
            len(point) not in (2, 3) or not all(math.isfinite(v) for v in point)
            for point in self.ground_points_m
        ):
            raise ValueError("Ground coordinates must be finite XY or XYZ points")


def make_em_request(
    design, study: EMStudy, *, backend: str | None = None, evidence=None
) -> CalculationRequest:
    """Bind the study and selected solver to immutable layout data."""
    if not isinstance(study, EMStudy):
        raise TypeError("Use EMStudy to configure the electromagnetic calculation")
    if evidence is not None or (
        study.stack is None and getattr(design.pdk, "process_evidence", None) is not None
    ):
        from .qualification import build_em_request

        return build_em_request(design, evidence=evidence, study=study, backend=backend)
    model = layout_snapshot(design)
    model["em_study"] = asdict(study)
    return CalculationRequest(
        "electromagnetics.solve",
        AnalysisContext(design.name, content_revision(model), model["technology"]["name"]),
        options={"requested_backend": backend},
        model=model,
    )


class EMService:
    """Dispatch overlapping study capabilities by explicitly selected solver."""

    def __init__(self, backends=()):
        self._services = {}
        self._studies = {}
        for backend in backends:
            self.register(backend)

    def register(self, backend):
        """Register a solver implementing the EDA-Q calculation backend contract."""
        if backend.name in self._services or not backend.studies:
            raise ValueError(f"Invalid or duplicate EM backend {backend.name!r}")
        self._services[backend.name] = CalculationService([backend])
        self._studies[backend.name] = tuple(sorted(backend.studies))

    def capabilities(self) -> dict:
        """Map registered solvers to supported study names."""
        return dict(self._studies)

    def evaluate(self, request: CalculationRequest):
        """Evaluate with the requested solver and check revision and provenance."""
        name = _select_backend(self._services, request.options.get("requested_backend"))
        study = request.model.get("em_study")
        if study is not None and study["kind"] not in self._studies[name]:
            raise BackendUnavailable(f"{name} supports EM studies {self._studies[name]}")
        return self._services[name].evaluate(request)
