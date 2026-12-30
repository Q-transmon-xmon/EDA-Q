"""QEMNet V2 frequency-domain surrogate for the reference two-port unit cell."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from edaq.interfaces.analysis import BackendUnavailable, Quantity

_FEATURES = (
    "pad_width",
    "pad_height",
    "pad_gap",
    "resonator_length",
    "resonator_width",
    "resonator_gap",
    "coupling_length",
    "coupling_gap",
    "Lj",
)
_CHANNELS = tuple(
    f"S{i}{j}_{part}" for i, j in ((1, 1), (2, 1), (1, 2), (2, 2)) for part in ("re", "im")
)
_MEMBERS = ("model.pt", "member_2.pt", "member_3.pt", "member_4.pt", "member_5.pt")


@dataclass(frozen=True)
class QEMNetResult:
    """Complex S[f, receive, excite] on the LP1.tie, LP2.tie port basis."""

    frequency_hz: np.ndarray
    scattering: np.ndarray
    model_sha256: tuple[str, ...]
    ports: tuple[str, str] = ("LP1.tie", "LP2.tie")
    extrapolated_features: tuple[str, ...] = ()


class QEMNetPredictor:
    """Load the five Cartesian MLPs once and reuse them across frequency sweeps.

    The geometry and process are those of the V2 single cell with a linearized
    Josephson junction. Use the field backends to solve other geometry, materials
    or port configurations. Geometry magnitudes are in mm and Lj is in nH;
    input values may also be EDA-Q Quantity objects.
    """

    feature_names = _FEATURES

    def __init__(self):
        try:
            import torch
        except ImportError as exc:
            raise BackendUnavailable("Install edaq[learned-design] to use QEMNet") from exc
        root = Path(__file__).with_name("_qemnet_models")
        members = tuple(json.loads((root / "members.json").read_text(encoding="utf-8")))
        if members != _MEMBERS:
            raise ValueError("Expected the five QEMNet V2 ensemble members in frozen order")
        freeze = json.loads((root / "freeze.json").read_text(encoding="utf-8"))
        domain = json.loads((root / "domain.json").read_text(encoding="utf-8"))
        self._bounds = domain["marginal_training_bounds"]
        self._torch = torch
        self._models = []
        hashes = []
        for member, metadata in zip(members, freeze["seeds"], strict=True):
            path = root / member
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != metadata["sha256"]:
                raise ValueError(f"QEMNet member checksum mismatch: {member}")
            checkpoint = torch.load(path, map_location="cpu", weights_only=True)
            self._models.append(self._load_member(checkpoint))
            hashes.append(digest)
        self._hashes = tuple(hashes)

    def _load_member(self, checkpoint):
        nn = self._torch.nn
        config = checkpoint["config"]
        if (
            tuple(checkpoint["features"]) != (*_FEATURES, "frequency_GHz")
            or tuple(checkpoint["targets"]) != _CHANNELS
            or checkpoint["frequency_points"] != 801
            or config.get("architecture_family", "standard") != "standard"
            or config.get("representation", "cartesian") != "cartesian"
        ):
            raise ValueError("Unsupported QEMNet V2 checkpoint contract")
        activation = {"silu": nn.SiLU, "relu": nn.ReLU, "tanh": nn.Tanh}[config["activation"]]
        width = config["hidden_dim"]
        layers = [nn.Linear(len(_FEATURES) + 1, width), activation()]
        for _ in range(config["depth"] - 1):
            layers.extend((nn.Linear(width, width), activation()))
        layers.append(nn.Linear(width, len(_CHANNELS)))
        model = nn.Module()
        model.network = nn.Sequential(*layers)
        model.load_state_dict(checkpoint["model_state"])
        model.eval()
        scalers: list[Any] = []
        for prefix, size in (("input", len(_FEATURES) + 1), ("target", len(_CHANNELS))):
            mean, std = checkpoint[f"{prefix}_mean"], checkpoint[f"{prefix}_std"]
            if (
                mean.shape != (size,)
                or std.shape != (size,)
                or not self._torch.isfinite(mean).all()
                or not self._torch.isfinite(std).all()
                or not (std > 0).all()
            ):
                raise ValueError(f"Invalid QEMNet {prefix} normalization")
            scalers.extend((mean, std))
        return model.network, *scalers

    def predict(
        self, parameters: Mapping[str, float | Quantity], *, frequency_hz=None
    ) -> QEMNetResult:
        """Predict complex two-port S on all 801 training frequencies by default.

        An explicit frequency sweep must increase strictly within 4–10 GHz.
        Features beyond the marginal envelope of the training samples are flagged.
        """
        if parameters.keys() != set(_FEATURES):
            raise ValueError(f"QEMNet requires exactly {', '.join(_FEATURES)}")
        geometry = []
        for feature in _FEATURES:
            value = parameters[feature]
            unit = "nH" if feature == "Lj" else "mm"
            geometry.append(value.to(unit).value if isinstance(value, Quantity) else float(value))
        if not np.isfinite(geometry).all() or min(geometry) <= 0:
            raise ValueError(
                "QEMNet dimensions and junction inductance must be finite and positive"
            )
        frequencies = (
            np.linspace(4e9, 10e9, 801)
            if frequency_hz is None
            else np.array(frequency_hz, dtype=float)
        )
        if (
            frequencies.ndim != 1
            or not frequencies.size
            or not np.isfinite(frequencies).all()
            or np.any(np.diff(frequencies) <= 0)
            or frequencies[0] < 4e9
            or frequencies[-1] > 10e9
        ):
            raise ValueError("QEMNet frequencies must increase strictly within 4–10 GHz (in Hz)")
        inputs = np.column_stack(
            (np.broadcast_to(geometry, (len(frequencies), len(geometry))), frequencies / 1e9)
        )
        torch = self._torch
        x = torch.as_tensor(inputs, dtype=torch.float32)
        with torch.inference_mode():
            members = [
                (model((x - x_mean) / x_std) * s_std + s_mean).numpy()
                for model, x_mean, x_std, s_mean, s_std in self._models
            ]
        channels = np.mean(members, axis=0)
        values = channels[:, 0::2] + 1j * channels[:, 1::2]
        scattering = values[:, [0, 2, 1, 3]].reshape(-1, 2, 2)
        if not np.isfinite(scattering).all():
            raise ValueError("QEMNet prediction is nonfinite for the supplied parameters")
        extrapolated = tuple(
            name
            for name, value in zip(_FEATURES, geometry, strict=True)
            if not self._bounds[name][0] <= value <= self._bounds[name][1]
        )
        return QEMNetResult(
            frequencies, scattering, self._hashes, extrapolated_features=extrapolated
        )
