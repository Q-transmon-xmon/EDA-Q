"""
Example: Export design to HFSS for simulation.

Demonstrates:
- Design creation
- HFSS export
- Simulation setup
"""

import sys

# Ensure UTF-8 console output on Windows (avoids UnicodeEncodeError with
# characters such as the micro sign or check marks under the cp1252 code page).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from edaq.core import Design
from edaq.elements.qubits import Transmon
from edaq.elements.resonators import ReadoutResonator
from edaq.renderers import HFSSRenderer

# Create design
design = Design(
    name="hfss_simulation_demo",
    chip_size=(8e-3, 8e-3)
)

# Add Transmon qubit
q1 = design.add_component(
    Transmon,
    'Q1',
    pos_x='0mm',
    pos_y='0mm',
    pad_width='400um',
    pad_height='200um',
    jj_width='180nm',
    neighbors=[]
)

# Add readout resonator
res = design.add_component(
    ReadoutResonator,
    'R1',
    start_point=[0, 500e-6],
    resonance_freq='7GHz',
    width='10um',
    gap='6um',
    direction='90deg',
    meandered=True,
    meander_width='150um'
)

print("=" * 70)
print("HFSS SIMULATION EXPORT")
print("=" * 70)
print(f"Design: {design.name}")
print(f"Components: {len(design.components)}")
print()

# Create HFSS renderer
print("Creating HFSS renderer...")
renderer = HFSSRenderer(
    design,
    solution_type='Eigenmode',  # or 'DrivenModal'
    frequency='5GHz'
)

# Check availability
info = renderer.get_simulation_info()
print()
print("Simulation Setup:")
print(f"  Solution type: {info['solution_type']}")
print(f"  Frequency: {info['frequency']}")
print(f"  Components: {info['components']}")
print(f"  Geometries: {info['geometries']}")
print(f"  pyaedt available: {info['available']}")
print()

if info['available']:
    # Export to HFSS
    print("Exporting to HFSS...")
    try:
        renderer.export('hfss_simulation_demo.aedt')
        print()
        print("✅ HFSS export complete!")
        print("   File: hfss_simulation_demo.aedt")
        print()
        print("Next steps:")
        print("  1. Open the .aedt file in Ansys HFSS")
        print("  2. Review geometry and ports")
        print("  3. Run eigenmode analysis")
        print("  4. Extract frequencies and Q-factors")
    except Exception as e:
        print(f"✗ Export failed: {e}")
else:
    print("⚠️  pyaedt not installed")
    print()
    print("To enable HFSS export:")
    print("  pip install pyaedt")
    print()
    print("Note: HFSS simulation requires Ansys Electronics Desktop")

print()
print("=" * 70)
