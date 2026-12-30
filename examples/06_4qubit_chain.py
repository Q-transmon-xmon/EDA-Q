"""
Example: Create a 4-qubit chain with couplers.

Demonstrates:
- Multiple qubits in a chain
- Capacitive couplers between qubits
- Readout resonators for each qubit
- Complete quantum processor design
"""

import sys

# Ensure UTF-8 console output on Windows (avoids UnicodeEncodeError with
# characters such as the micro sign or check marks under the cp1252 code page).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from pathlib import Path
from edaq._paths import state_dir
from edaq.core import Design
from edaq.elements.qubits import Transmon
from edaq.elements.couplers import CapacitiveCoupler
from edaq.elements.resonators import ReadoutResonator
from edaq.renderers import MatplotlibRenderer

# Create design
design = Design(
    name="4qubit_chain",
    chip_size=(12e-3, 8e-3),
    metadata={
        'description': '4-qubit linear chain with tunable couplers',
        'topology': 'linear'
    }
)

# Qubit positions (linear chain)
qubit_positions = [
    ('Q1', -4.5e-3, 0),
    ('Q2', -1.5e-3, 0),
    ('Q3', 1.5e-3, 0),
    ('Q4', 4.5e-3, 0)
]

# Add qubits
qubits = []
for name, x, y in qubit_positions:
    q = design.add_component(
        Transmon,
        name,
        pos_x=f'{x}m',
        pos_y=f'{y}m',
        pad_width='350um',
        pad_height='180um',
        pad_gap='25um',
        neighbors=['N', 'E', 'S', 'W']  # Generic geometry; topology routing uses build_layout.
    )
    qubits.append(q)

# Add couplers between adjacent qubits
couplers = []
coupler_distance = 3e-3  # 3mm between qubits

for i in range(len(qubits) - 1):
    coupler_name = f'C{i+1}{i+2}'
    coupler_x = (qubit_positions[i][1] + qubit_positions[i+1][1]) / 2

    coupler = design.add_component(
        CapacitiveCoupler,
        coupler_name,
        pos_x=f'{coupler_x}m',
        pos_y='0m',
        finger_count=5,
        finger_length='60um',
        finger_width='8um',
        finger_gap='5um'
    )
    couplers.append(coupler)

# Add readout resonators (positioned above each qubit)
resonators = []
for i, (name, x, y) in enumerate(qubit_positions):
    res_name = f'R{i+1}'
    res = design.add_component(
        ReadoutResonator,
        res_name,
        start_point=[x, y + 400e-6],  # 400um above qubit
        resonance_freq=f'{7.0 + i * 0.1}GHz',  # Slightly different frequencies
        width='10um',
        gap='6um',
        direction='90deg',
        meandered=True,
        meander_width='150um'
    )
    resonators.append(res)

# Print summary
print("=" * 80)
print("4-QUBIT LINEAR CHAIN DESIGN")
print("=" * 80)
print(f"Design: {design.name}")
print(f"Chip size: {design.chip_size[0]*1e3:.1f} mm × {design.chip_size[1]*1e3:.1f} mm")
print()

print("COMPONENTS:")
print(f"  Qubits:     {len(qubits)}")
print(f"  Couplers:   {len(couplers)}")
print(f"  Resonators: {len(resonators)}")
print(f"  Total:      {len(design.components)}")
print()

print("QUBIT DETAILS:")
for i, (name, x, y) in enumerate(qubit_positions):
    q = qubits[i]
    print(f"  {name}: Position ({x*1e3:+.2f}, {y*1e3:+.2f}) mm")
    print(f"       Ports: {len(q.ports)} - {', '.join(q.ports.list()[:3])}")
print()

print("COUPLER DETAILS:")
for i, coupler in enumerate(couplers):
    cap_est = coupler.estimate_capacitance()
    print(f"  C{i+1}{i+2}: {coupler.finger_count} fingers, "
          f"~{cap_est*1e15:.2f} fF (estimated)")
print()

print("RESONATOR DETAILS:")
for i, res in enumerate(resonators):
    length = res.get_actual_length()
    print(f"  R{i+1}: {res.resonance_freq*1e-9:.2f} GHz, "
          f"Length {length*1e3:.2f} mm")
print()

# Geometry statistics
print("GEOMETRY:")
print(f"  Total entries: {len(design.geometry)}")
polys = design.geometry.polygons
print(f"  Polygons: {len(polys)}")
print(f"  Layers: {', '.join(polys['layer'].unique())}")
print()

# Render
print("Rendering visualization...")
renderer = MatplotlibRenderer(
    design,
    figsize=(16, 10),
    dpi=150,
    show_ports=False,  # Too many ports for clarity
    show_refpoints=False
)

# Export
OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

renderer.export(str(OUTPUT / '4qubit_chain.png'), dpi=300)
design.save(str(OUTPUT / '4qubit_chain.pkl'))

print()
print("✅ Design complete!")
print("   - Visualization: 4qubit_chain.png")
print("   - Design file: 4qubit_chain.pkl")
print()
print("Close the matplotlib window to exit...")
print("=" * 80)

# Show
renderer.show()
