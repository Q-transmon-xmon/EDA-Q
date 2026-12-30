"""Generate a real native Metal qubit and import its electrical pins into v4."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir

from edaq.core import Design  # noqa: E402
from edaq.devices.metal_component import metal_component_library  # noqa: E402
from edaq.pdk.metal import MetalProvider  # noqa: E402


def main():
    provider = MetalProvider()
    library = metal_component_library(provider)
    design = Design("metal_example", pdk=provider)
    qubit = library.devices["metal.qubits.TransmonCross"].create(
        design,
        "Q0",
        pos_x="1mm",
        rotation="90deg",
        native_options={"connection_pads": {"readout": {"connector_location": 0}}},
        terminal_bindings={"readout": {"role": "readout", "unused": "external"}},
    )
    output = state_dir(ROOT) / "artifacts/metal_library"
    output.mkdir(parents=True, exist_ok=True)
    provider.catalog.write_manifest(output / "manifest.json")
    for extension in ("gds", "oas"):
        qubit.native_artifact.write(output / f"qubit.{extension}")
    (output / "native_model.json").write_text(
        json.dumps(qubit.analysis_model, indent=2), encoding="utf-8"
    )
    print(qubit.get_terminal("readout"))


if __name__ == "__main__":
    main()
