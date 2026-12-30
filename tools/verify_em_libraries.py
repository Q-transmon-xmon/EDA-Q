"""Run a native electrostatic check on a standalone device from a selected PDK.

Run separately for each PDK and solver. The common silicon and metal parameters
define a comparison coupon. They are independent of foundry qualification.
"""

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

import numpy as np

from edaq._paths import state_dir
from edaq.core import Design
from edaq.electromagnetics import (
    AnsysBackend,
    COMSOLBackend,
    EMService,
    EMStudy,
    PalaceBackend,
    simulate_electromagnetics,
)
from edaq.pdk.qualification import ProcessEvidence
from edaq.pdk.registry import get_project_backend


def device(name):
    if name == "sqdmetal":
        from edaq.pdk.sqdmetal import SQDMetalProvider

        provider = SQDMetalProvider()
    else:
        provider = get_project_backend(name).provider("")
    design = Design("cell_" + name, chip_size=(1.4e-3, 1.4e-3), pdk=provider)
    if name == "qfoundry":
        from edaq.elements.qubits.contract_island import ContractIsland

        design.add_component(ContractIsland, "pads", island_width="200um", island_height="100um")
    elif name == "qpdk":
        from edaq.devices.qpdk_component import QPDKComponent

        design.add_component(
            QPDKComponent, "line", element="straight", native_options={"length": 180}
        )
    elif name == "kqcircuits":
        from edaq.devices.kqcircuits_component import KQComponent

        design.add_component(KQComponent, "qubit", element="kqc.qubits.Swissmon")
    else:
        from edaq.devices.metal_component import MetalComponent

        if name == "sqdmetal":
            design.add_component(
                MetalComponent,
                "cross",
                element="sqdmetal.Xmon.Xmon",
                native_options={"cross_width": "150um"},
            )
        else:
            design.add_component(
                MetalComponent, "pad", element="metal.terminations.LaunchpadWirebond"
            )
    return design


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdk", choices=["qfoundry", "sqdmetal", "metal", "qpdk", "kqcircuits"])
    parser.add_argument("solver", choices=["comsol", "ansys", "palace"])
    parser.add_argument("--mesh-um", type=float, default=90)
    parser.add_argument(
        "--output",
        type=Path,
        default=state_dir(Path(__file__).resolve().parents[1])
        / "artifacts/em/library-verification",
    )
    args = parser.parse_args()
    design = device(args.pdk)
    evidence = ProcessEvidence(
        source="Comparison coupon design parameters",
        materials={
            "Si": {
                "kind": "dielectric",
                "source": "test wafer",
                "relative_permittivity": 11.45,
                "loss_tangent": 0,
            },
            "metal": {"kind": "conductor", "source": "test copper", "conductivity_S_m": 5.8e7},
        },
        stackup=(
            {"chip": "main", "semantic_layer": None, "material": "Si", "thickness_m": 250e-6},
            {
                "chip": "main",
                "semantic_layer": "base_metal",
                "material": "metal",
                "thickness_m": 100e-9,
                "additional_layers": ("M1_ETCH",) if args.pdk == "qpdk" else (),
                "ground_plane": args.pdk in ("kqcircuits", "sqdmetal", "qfoundry"),
            },
        ),
    )
    root = args.output / args.pdk / args.solver
    version = os.getenv("EDAQ_TUTORIAL_EM_ANSYS_VERSION")
    solvers = {
        "comsol": lambda: COMSOLBackend(root),
        "ansys": lambda: AnsysBackend(root, version=version, non_graphical=version != "2022.1"),
        "palace": lambda: PalaceBackend(
            root,
            command=json.loads(
                os.environ.get("EDAQ_TUTORIAL_EM_PALACE_COMMAND_JSON", '["palace"]')
            ),
        ),
    }
    result = simulate_electromagnetics(
        design,
        study=EMStudy(
            "capacitance",
            max_element_m=args.mesh_um * 1e-6,
            tolerance=0.005 if args.solver == "ansys" else 1e-6,
            padding_m=150e-6,
        ),
        evidence=evidence,
        service=EMService([solvers[args.solver]()]),
    )
    n = len(result.evidence["conductors"])
    matrix = np.array(
        [[result.outputs[f"C.{i+1}.{j+1}"].to("F").value for j in range(n)] for i in range(n)]
    )
    scale = float(np.max(np.abs(matrix)))
    asymmetry = float(np.max(np.abs(matrix - matrix.T)))
    if (
        scale <= 0
        or asymmetry > 1e-3 * scale
        or np.min(np.linalg.eigvalsh((matrix + matrix.T) / 2)) <= 0
    ):
        raise ValueError(f"Capacitance matrix fails reciprocity or positive energy: {matrix}")
    report = Path(result.evidence["directory"]) / "comparison.json"
    report.write_text(
        json.dumps({**asdict(result), "reciprocity_error_F": asymmetry}, indent=2), encoding="utf-8"
    )
    print({key: q.to("fF").value for key, q in result.outputs.items()}, report)


if __name__ == "__main__":
    main()
