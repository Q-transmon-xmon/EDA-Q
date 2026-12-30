"""
Quick start example: Create your first quantum chip with a Transmon qubit.

This example demonstrates the new EDA-Q v4.0 API.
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

# Create a design
design = Design(
    name="my_first_qubit",
    chip_size=(5e-3, 5e-3),  # 5mm x 5mm chip
    metadata={
        'author': 'Your Name',
        'project': 'Quick Start Tutorial'
    }
)

# Add a Transmon qubit
q1 = design.add_component(
    Transmon,
    'Q1',
    pos_x='0mm',
    pos_y='0mm',
    pad_width='400um',
    pad_height='200um',
    pad_gap='30um',
    jj_width='200nm',
    neighbors=['N', 'E', 'S', 'W']
)

# Print component information
print("=" * 60)
print("TRANSMON QUBIT CREATED")
print("=" * 60)
print(f"Component: {q1}")
print(f"Position: ({q1.pos_x*1e3:.3f} mm, {q1.pos_y*1e3:.3f} mm)")
print(f"Pad width: {q1.pad_width*1e6:.1f} μm")
print(f"Pad height: {q1.pad_height*1e6:.1f} μm")
print(f"Junction width: {q1.jj_width*1e9:.1f} nm")
print()

# List ports
print("PORTS:")
for port_name in q1.ports.list():
    port = q1.ports.get(port_name)
    print(f"  {port_name:15s} @ ({port['position'][0]*1e6:7.1f}, {port['position'][1]*1e6:7.1f}) μm, "
          f"direction: {port['direction']:3.0f}°")
print()

# List reference points
print("REFERENCE POINTS:")
for ref_name, (x, y) in q1.refpoints.items():
    print(f"  {ref_name:20s} @ ({x*1e6:7.1f}, {y*1e6:7.1f}) μm")
print()

# Geometry statistics
print("GEOMETRY:")
print(f"  Total entries: {len(design.geometry)}")
print(f"  Polygons: {len(design.geometry.polygons)}")
print(f"  Bounding box: {[f'{x*1e6:.1f}' for x in q1.get_bounding_box()]} μm")
print()

# Save design
OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

design.save(str(OUTPUT / 'my_first_qubit.pkl'))
print("✅ Design saved to 'my_first_qubit.pkl'")

# Export to GDS (when renderer is implemented)
# design.render('gds', 'my_first_qubit.gds')
# print("✅ GDS exported to 'my_first_qubit.gds'")

print()
print("=" * 60)
print("SUCCESS! Your first quantum chip design is complete!")
print("=" * 60)
