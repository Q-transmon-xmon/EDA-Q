"""
Example: Export design to GDS format.

Demonstrates:
- Creating a complete quantum chip
- Exporting to GDSII format
- Using both gdspy and gdstk backends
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
from edaq.elements.resonators import ReadoutResonator
from edaq.renderers import GDSRenderer

# Create design
design = Design(
    name="gds_export_demo",
    chip_size=(8e-3, 8e-3),
    metadata={'fab': 'demo', 'version': '1.0'}
)

# Add qubit
q1 = design.add_component(
    Transmon,
    'Q1',
    pos_x='0mm',
    pos_y='0mm',
    pad_width='400um',
    pad_height='200um',
    jj_width='180nm'
)

# Add resonator
res = design.add_component(
    ReadoutResonator,
    'R1',
    start_point=[0, 500e-6],
    resonance_freq='7GHz',
    width='10um',
    gap='6um',
    meandered=True
)

print("=" * 70)
print("GDS EXPORT DEMO")
print("=" * 70)
print(f"Design: {design.name}")
print(f"Components: {len(design.components)}")
print()

# Create GDS renderer
print("Creating GDS renderer...")
renderer = GDSRenderer(
    design,
    backend='gdstk',  # Included in the base installation.
    unit=1e-6,        # 1 micrometer
    precision=1e-9    # 1 nanometer
)

# Get statistics
stats = renderer.get_statistics()
print()
print("Geometry Statistics:")
print(f"  Total polygons: {stats['total_polygons']}")
print(f"  Components: {stats['components']}")
print(f"  Layers:")
for layer_name, layer_stats in stats['layers'].items():
    print(f"    {layer_name:15s}: {layer_stats['count']:3d} polygons "
          f"({layer_stats['normal']} normal, {layer_stats['subtract']} cutouts)")
print()

# Export to GDS
print("Exporting to GDS...")
OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

renderer.export(str(OUTPUT / 'gds_export_demo.gds'))

print()
print("✅ GDS export complete!")
print("   File: gds_export_demo.gds")
print()
print("You can view this file with:")
print("  - KLayout (https://www.klayout.de/)")
print("  - gdsview")
print("  - Any GDS viewer")
print("=" * 70)
