"""
Example: Create a 2-qubit chip with coupling.

Demonstrates:
- Multiple components
- Spatial arrangement
- Component interaction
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

# Create design
design = Design(name="two_qubit_chip", chip_size=(10e-3, 10e-3))

# Add two qubits with 3mm separation
q1 = design.add_component(
    Transmon,
    'Q1',
    pos_x='-1.5mm',
    pos_y='0mm',
    pad_width='400um',
    pad_height='200um'
)

q2 = design.add_component(
    Transmon,
    'Q2',
    pos_x='1.5mm',
    pos_y='0mm',
    pad_width='400um',
    pad_height='200um'
)

# Print design summary
print("=" * 60)
print("TWO-QUBIT CHIP DESIGN")
print("=" * 60)
print(f"Design: {design.name}")
print(f"Chip size: {design.chip_size[0]*1e3:.1f} mm × {design.chip_size[1]*1e3:.1f} mm")
print(f"Number of components: {len(design.components)}")
print()

print("QUBITS:")
for name, comp in design.components.items():
    print(f"  {name}: {comp.__class__.__name__}")
    print(f"    Position: ({comp.pos_x*1e3:.3f}, {comp.pos_y*1e3:.3f}) mm")
    print(f"    Ports: {', '.join(comp.ports.list())}")
print()

# Geometry statistics
print("GEOMETRY:")
print(f"  Total entries: {len(design.geometry)}")
base_metal = design.geometry.polygons[design.geometry.polygons['layer'] == 'base_metal']
junction = design.geometry.polygons[design.geometry.polygons['layer'] == 'junction']
print(f"  Base metal layer: {len(base_metal)} polygons")
print(f"  Junction layer: {len(junction)} polygons")
print()

# Save
OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

design.save(str(OUTPUT / 'two_qubit_chip.pkl'))
print("✅ Design saved!")
print("=" * 60)
