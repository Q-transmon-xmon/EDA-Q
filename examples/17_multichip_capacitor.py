"""Compare the capacitance of a two-die assembly from a component-only script."""

import argparse
import json
import os
from pathlib import Path

from edaq._paths import state_dir
from edaq.electromagnetics import (
    AnsysBackend,
    COMSOLBackend,
    EMService,
    PalaceBackend,
    simulate_electromagnetics,
)
from edaq.electromagnetics._plate_pair import plate_model

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", choices=["ansys", "comsol", "palace"])
    parser.add_argument("--mesh-um", type=float, default=80)
    parser.add_argument("--output", type=Path, default=state_dir(Path(__file__).resolve().parents[1]) / "artifacts/em/plates")
    args = parser.parse_args()
    backends = {
        "ansys": lambda: AnsysBackend(
            args.output,
            version=os.getenv("EDAQ_TUTORIAL_EM_ANSYS_VERSION"),
            non_graphical=os.getenv("EDAQ_TUTORIAL_EM_ANSYS_VERSION") != "2022.1",
        ),
        "comsol": lambda: COMSOLBackend(args.output),
        "palace": lambda: PalaceBackend(
            args.output,
            command=json.loads(os.getenv("EDAQ_TUTORIAL_EM_PALACE_COMMAND_JSON", '["palace"]')),
        ),
    }
    design, study = plate_model(args.mesh_um * 1e-6)
    if args.solver == "ansys":
        from dataclasses import replace

        study = replace(study, tolerance=0.01, adaptive_passes=12)
    result = simulate_electromagnetics(
        design, study=study, service=EMService([backends[args.solver]()])
    )
    print("Parallel-plate term (fringing excluded): 283.33 fF")
    for key, value in result.outputs.items():
        print(key, value.to("fF"))
    print(result.evidence)
