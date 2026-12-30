"""
Example: Create a complete single-qubit readout chain.

Demonstrates:
- Transmon qubit
- Readout resonator
- CPW feedline
- Component positioning
- Frequency design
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
from edaq.elements.transmission_lines import CPW

# Create design
design = Design(
    name="single_qubit_readout",
    chip_size=(8e-3, 8e-3),
    metadata={
        'description': 'Single qubit with readout resonator',
        'qubit_frequency': '5.5 GHz',
        'readout_frequency': '7.0 GHz'
    }
)

# Add Transmon qubit at center
qubit = design.add_component(
    Transmon,
    'Q1',
    pos_x='0mm',
    pos_y='0mm',
    pad_width='400um',
    pad_height='200um',
    pad_gap='30um',
    jj_width='180nm'
)

# Add readout resonator
# Position it above the qubit
resonator = design.add_component(
    ReadoutResonator,
    'R1',
    start_point=[0, 500e-6],  # 500um above qubit
    resonance_freq='7GHz',
    coupling_Q=5000,
    width='10um',
    gap='6um',
    direction='90deg',  # pointing up
    meandered=True,
    meander_width='200um'
)

# Add CPW feedline
# Horizontal line for coupling to resonator
feedline = design.add_component(
    CPW,
    'TL1',
    start_point=[-2e-3, 500e-6],  # Start from left edge
    end_point=[2e-3, 500e-6],     # End at right edge
    width='10um',
    gap='6um'
)

# Print design summary
print("=" * 70)
print("SINGLE-QUBIT READOUT CHAIN DESIGN")
print("=" * 70)
print(f"Design: {design.name}")
print(f"Chip size: {design.chip_size[0]*1e3:.1f} mm × {design.chip_size[1]*1e3:.1f} mm")
print()

print("COMPONENTS:")
print(f"  1. Qubit (Transmon)")
print(f"     - Position: ({qubit.pos_x*1e3:.2f}, {qubit.pos_y*1e3:.2f}) mm")
print(f"     - Pad size: {qubit.pad_width*1e6:.0f} × {qubit.pad_height*1e6:.0f} μm")
print(f"     - Junction: {qubit.jj_width*1e9:.0f} nm")
print()

print(f"  2. Readout Resonator")
print(f"     - Target frequency: {resonator.resonance_freq*1e-9:.2f} GHz")
print(f"     - Physical length: {resonator.get_actual_length()*1e3:.2f} mm")
print(f"     - Coupling Q: {resonator.coupling_Q:.0f}")
print()

print(f"  3. Feedline (CPW)")
print(f"     - Length: {feedline.get_length()*1e3:.2f} mm")
print(f"     - Impedance: Z₀ = 50 Ω (nominal)")
print()

# Geometry statistics
print("GEOMETRY:")
print(f"  Total entries: {len(design.geometry)}")
polys = design.geometry.polygons
base_metal = polys[polys['layer'] == 'base_metal']
junction = polys[polys['layer'] == 'junction']
subtract = polys[polys['subtract'] == True]
print(f"  Base metal: {len(base_metal)} polygons")
print(f"  Junction: {len(junction)} polygons")
print(f"  Ground cutouts: {len(subtract)} regions")
print()

# Port summary
print("CONNECTIVITY:")
all_ports = []
for name, comp in design.components.items():
    port_count = len(comp.ports)
    all_ports.extend(comp.ports.list())
    print(f"  {name:8s}: {port_count} ports - {', '.join(comp.ports.list()[:3])}")
    if port_count > 3:
        print(f"           {'':10s} {', '.join(comp.ports.list()[3:])}")

print()
print(f"Total ports: {len(all_ports)}")
print()

# Save design
OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

design.save(str(OUTPUT / 'single_qubit_readout.pkl'))
print("✅ Design saved to 'single_qubit_readout.pkl'")
print("=" * 70)
