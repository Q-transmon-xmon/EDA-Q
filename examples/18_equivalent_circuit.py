"""Solve the biased transmon anchor without a PDK or layout."""

from edaq.equivalent_circuit import CircuitElement, CircuitModel, calculate_equivalent_circuit
from edaq.interfaces import Quantity

if __name__ == "__main__":
    transmon = CircuitModel(
        "transmon",
        ("island",),
        (
            CircuitElement("C", 1, 0, Quantity(70, "fF")),
            CircuitElement("J", 1, 0, Quantity(8.3472, "GHz")),
        ),
        offset_charge=0.23,
    )
    result = calculate_equivalent_circuit(circuit=transmon)
    print(f"f01 = {result.outputs['f01'].value:.9f} GHz")
    print(f"anharmonicity = {result.outputs['anharmonicity'].to('MHz').value:.6f} MHz")
