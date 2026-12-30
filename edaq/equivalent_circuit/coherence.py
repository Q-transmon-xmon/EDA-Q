"""Loss budgets and Ramsey coherence for a selected circuit transition."""

import math
from dataclasses import asdict, dataclass

from edaq.interfaces.analysis import CalculationResult, Quantity, content_revision

_UNITS = {
    "quality_factor": "dimensionless",
    "loss_tangent": "dimensionless",
    "relaxation": "1/s",
    "dephasing": "1/s",
    "quasistatic": "Hz",
}


@dataclass(frozen=True)
class LossChannel:
    """A labelled quality factor, loss tangent, decay rate or RMS frequency noise.

    Participation is the mode energy fraction for a quality factor or loss
    tangent. Direct rates are exponential decay constants in inverse seconds.
    Quasistatic noise is the RMS detuning in Hz for independent Gaussian noise.
    """

    name: str
    kind: str
    value: Quantity
    participation: float = 1.0

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or self.kind not in _UNITS:
            raise ValueError("Specify a channel name and a supported loss kind")
        if not isinstance(self.value, Quantity):
            raise TypeError("Loss values require a Quantity")
        value = self.value.to(_UNITS[self.kind])
        if value.value < 0 or (self.kind == "quality_factor" and value.value == 0):
            raise ValueError("Loss values must be nonnegative and quality factors positive")
        if not math.isfinite(self.participation) or not 0 <= self.participation <= 1:
            raise ValueError("Participation must lie in [0, 1]")
        if self.kind not in {"quality_factor", "loss_tangent"} and self.participation != 1:
            raise ValueError("Participation only applies to material or quality-factor loss")
        object.__setattr__(self, "value", value)

    @classmethod
    def one_over_f(cls, name, *, amplitude, sensitivity, low, high):
        """Convert one-sided A²/f noise of a dimensionless bias to RMS detuning.

        Sensitivity is df/dx in Hz for normalized bias x, such as flux in
        units of the flux quantum. The selected bandwidth must be quasistatic
        over the Ramsey observation interval. This uses first-order response.
        """
        lower = low.to("Hz").value
        upper = high.to("Hz").value
        if not 0 < lower < upper or not math.isfinite(amplitude) or amplitude < 0:
            raise ValueError("Require nonnegative noise amplitude and 0 < low < high")
        sigma = abs(sensitivity.to("Hz").value) * amplitude
        return cls(
            name,
            "quasistatic",
            Quantity(sigma * math.sqrt(math.log(upper) - math.log(lower)), "Hz"),
        )

    @classmethod
    def parallel_resistor(cls, name, *, resistance, capacitance):
        """Use 1/RC for a weakly damped parallel RLC mode with effective C."""
        r = resistance.to("ohm").value
        c = capacitance.to("F").value
        if r <= 0 or c <= 0:
            raise ValueError("Resistance and capacitance must be positive")
        return cls(name, "relaxation", Quantity(1 / r / c, "1/s"))


def calculate_coherence(result: CalculationResult, channels, *, frequency_key="f01"):
    """Combine independent loss channels for one frequency in a solved result.

    Ramsey coherence has envelope exp(-gamma*t-(g*t)^2), where
    gamma=1/(2*T1)+Gamma_phi and g=sqrt(2)*pi*sigma_f. T2 and Tphi
    are the 1/e times. Infinite times and Q are recorded as unbounded
    in evidence, since exchange quantities represent finite values.
    """
    if not isinstance(result, CalculationResult):
        raise TypeError("A solved CalculationResult is required")
    channels = tuple(channels)
    if any(not isinstance(channel, LossChannel) for channel in channels):
        raise TypeError("Each channel must be a LossChannel")
    if len({channel.name for channel in channels}) != len(channels):
        raise ValueError("Loss channel names must be unique")
    if frequency_key not in result.outputs:
        raise ValueError(f"Result has no selected frequency {frequency_key!r}")
    frequency = result.outputs[frequency_key].to("Hz")
    if frequency.value <= 0:
        raise ValueError("The selected transition frequency must be positive")

    omega = 2 * math.pi * frequency.value
    relaxation: list[float] = []
    dephasing: list[float] = []
    noise: list[float] = []
    outputs = {"frequency": frequency}
    for channel in channels:
        value = channel.value.value
        if channel.kind == "quality_factor":
            value = omega * channel.participation / value
        elif channel.kind == "loss_tangent":
            value = omega * channel.participation * value
        if channel.kind == "quasistatic":
            noise.append(value)
            outputs[f"channel.{channel.name}.frequency_rms"] = Quantity(value, "Hz")
        else:
            (dephasing if channel.kind == "dephasing" else relaxation).append(value)
            outputs[f"channel.{channel.name}.rate"] = Quantity(value, "1/s")

    gamma1 = math.fsum(relaxation)
    gamma_phi = math.fsum(dephasing)
    sigma = math.hypot(*noise)
    gaussian = math.sqrt(2) * math.pi * sigma
    outputs.update(
        loss_rate=Quantity(gamma1, "1/s"),
        dephasing_rate=Quantity(gamma_phi, "1/s"),
        frequency_rms=Quantity(sigma, "Hz"),
    )
    unbounded = []
    for name, rate in (("T1", gamma1), ("Tphi", gamma_phi), ("T2", gamma1 / 2 + gamma_phi)):
        g = 0.0 if name == "T1" else gaussian
        inverse_time = rate / 2 + math.hypot(rate / 2, g)
        if inverse_time:
            outputs[name] = Quantity(1 / inverse_time, "s")
        else:
            unbounded.append(name)
    if gamma1:
        outputs["Q"] = Quantity(omega / gamma1, "dimensionless")
    else:
        unbounded.append("Q")

    evidence = {
        "source_request_id": result.request_id,
        "source_backend": result.backend,
        "frequency_key": frequency_key,
        "frequency": asdict(frequency),
        "model": "independent_weak_loss_and_ramsey",
        "channels": [asdict(channel) for channel in channels],
        "unbounded": unbounded,
    }
    return CalculationResult(
        content_revision(evidence),
        result.context,
        outputs,
        "edaq.equivalent_circuit.coherence",
        evidence,
    )
