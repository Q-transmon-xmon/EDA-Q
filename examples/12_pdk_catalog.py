"""Inspect and generate a source-backed PDK component without guessing pin semantics."""

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir

from edaq.core import Design  # noqa: E402
from edaq.devices.pdk_component import native_component_library  # noqa: E402
from edaq.pdk.providers import QFoundryProvider  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--pdk", default="")
    parser.add_argument("--element", default="qfoundry.qubits.TransmonStar")
    parser.add_argument("--output", type=Path, default=state_dir(ROOT) / "artifacts/pdk_example")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    provider = QFoundryProvider(args.pdk)
    design = Design("native_pdk_example", pdk=provider)
    library = native_component_library(provider)
    component = library.devices[args.element].create(design, "native", native_parameters={})
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    native = component.native_artifact
    native.write(output / "native.gds")
    native.write(output / "native.oas")
    provider.catalog.write_manifest(output / "manifest.json")
    (output / "component.json").write_text(
        json.dumps(
            {
                "element": args.element,
                "parameter_schema": provider.catalog.parameters(args.element),
                "metadata": component.metadata,
                "native_ports": native.ports(),
                "routing_qualified": False,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"{args.element}: {len(native.layers())} layers, {len(component.terminals)} native pins")
    print(output)


if __name__ == "__main__":
    main()
