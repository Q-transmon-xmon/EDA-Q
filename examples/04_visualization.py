"""
Example: Visualize quantum chip designs with matplotlib.

Demonstrates:
- Creating a multi-qubit design
- Rendering with MatplotlibRenderer
- Exporting to PNG/PDF
- Interactive visualization
"""

import sys

# Ensure UTF-8 console output on Windows (avoids UnicodeEncodeError with
# characters such as the micro sign or check marks under the cp1252 code page).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from pathlib import Path
from edaq._paths import state_dir
from edaq.core import Design
from edaq.elements.qubits import Transmon, Xmon
from edaq.elements.resonators import ReadoutResonator
from edaq.elements.transmission_lines import CPW
from edaq.renderers import MatplotlibRenderer

# Create design
design = Design(
    name="visualization_demo",
    chip_size=(6e-3, 6e-3)
)

# Add two Transmon qubits
q1 = design.add_component(
    Transmon,
    'Q1',
    pos_x='-1.2mm',
    pos_y='0mm',
    pad_width='350um',
    pad_height='180um',
    neighbors=['N', 'E', 'S', 'W']  # Generic component gallery; all coupling pads enabled.
)

q2 = design.add_component(
    Transmon,
    'Q2',
    pos_x='1.2mm',
    pos_y='0mm',
    pad_width='350um',
    pad_height='180um',
    neighbors=['N', 'E', 'S', 'W']
)

# Add an Xmon in the middle
xmon = design.add_component(
    Xmon,
    'X1',
    pos_x='0mm',
    pos_y='1.5mm',
    arm_length='180um',
    arm_width='35um'
)

print("=" * 70)
print("VISUALIZATION DEMO")
print("=" * 70)
print(f"Design: {design.name}")
print(f"Components: {len(design.components)}")
print(f"  - 2 Transmon qubits")
print(f"  - 1 Xmon qubit")
print()

# Create renderer
renderer = MatplotlibRenderer(
    design,
    figsize=(14, 12),
    dpi=150,
    show_ports=True,
    show_refpoints=False
)

print("Rendering with Matplotlib...")

# Render and show
fig = renderer.render()

# Export to files
OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

renderer.export(str(OUTPUT / 'visualization_demo.png'), dpi=300)
renderer.export(str(OUTPUT / 'visualization_demo.pdf'))

print()
print("✅ Visualization complete!")
print("   - PNG: visualization_demo.png (300 DPI)")
print("   - PDF: visualization_demo.pdf")
print()
print("Close the matplotlib window to continue...")
print("=" * 70)

# Show interactive plot
renderer.show()
