"""
Component showcase: Display all available components.

This script creates instances of all available components and
renders them in a comprehensive gallery view.
"""

import sys

# Ensure UTF-8 console output on Windows (avoids UnicodeEncodeError with
# characters such as the micro sign or check marks under the cp1252 code page).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle as MPLRect

from pathlib import Path
from edaq._paths import state_dir
from edaq.core import Design
from edaq.elements.shapes import Rectangle
from edaq.elements.qubits import Transmon, Xmon
from edaq.elements.resonators import ReadoutResonator
from edaq.elements.transmission_lines import CPW
from edaq.elements.couplers import CapacitiveCoupler, TunableCoupler
from edaq.elements.launchers import LaunchPad
from edaq.elements.airbridges import AirBridge
from edaq.renderers import MatplotlibRenderer, GDSRenderer


OUTPUT = state_dir(Path(__file__).resolve().parents[1]) / "artifacts/examples"
OUTPUT.mkdir(parents=True, exist_ok=True)
print(f"Output: {OUTPUT}")

def create_component_gallery():
    """Create a gallery of all components."""

    # Define component specifications
    components_specs = [
        # Basic shapes
        {
            'name': 'Rectangle',
            'class': Rectangle,
            'params': {'width': '200um', 'height': '100um'},
            'description': 'Basic rectangular shape'
        },

        # Qubits
        {
            'name': 'Transmon',
            'class': Transmon,
            'params': {
                'pad_width': '350um',
                'pad_height': '180um',
                'pad_gap': '25um',
                'jj_width': '180nm',
                'neighbors': []
            },
            'description': 'Transmon qubit with pocket'
        },
        {
            'name': 'Xmon',
            'class': Xmon,
            'params': {
                'arm_length': '180um',
                'arm_width': '35um',
                'center_size': '50um'
            },
            'description': 'Cross-shaped Xmon qubit'
        },

        # Resonators
        {
            'name': 'Resonator',
            'class': ReadoutResonator,
            'params': {
                'start_point': [0, 0],
                'resonance_freq': '7GHz',
                'width': '10um',
                'gap': '6um',
                'direction': '90deg',
                'meandered': True,
                'meander_width': '150um'
            },
            'description': 'Quarter-wave readout resonator'
        },

        # Transmission lines
        {
            'name': 'CPW',
            'class': CPW,
            'params': {
                'start_point': [-200e-6, 0],
                'end_point': [200e-6, 0],
                'width': '10um',
                'gap': '6um',
                'meander': False
            },
            'description': 'Coplanar waveguide'
        },

        # Couplers
        {
            'name': 'Coupler',
            'class': CapacitiveCoupler,
            'params': {
                'finger_count': 5,
                'finger_length': '60um',
                'finger_width': '8um',
                'finger_gap': '5um'
            },
            'description': 'Capacitive coupler'
        },
        {
            'name': 'TunableCoupler',
            'class': TunableCoupler,
            'params': {
                'orientation': 'horizontal',
                'pitch': '1450um',
                'island_width': '280um',
                'island_height': '100um',
                'island_gap': '40um',
                'squid_spacing': '40um',
                'corner_radius': '10um',
            },
            'description': 'Tunable coupler (scpd QF36)'
        },

        # Launchers
        {
            'name': 'LaunchPad',
            'class': LaunchPad,
            'params': {
                'pad_width': '250um',
                'pad_length': '300um',
                'taper_length': '150um'
            },
            'description': 'Launch pad for wire bonding'
        },

        # Airbridges
        {
            'name': 'AirBridge',
            'class': AirBridge,
            'params': {
                'bridge_length': '80um',
                'bridge_width': '3um',
                'pad_size': '30um'
            },
            'description': 'Air bridge crossover'
        }
    ]

    # Create individual designs for each component
    designs = []

    print("=" * 80)
    print("COMPONENT GALLERY GENERATION")
    print("=" * 80)
    print()

    for spec in components_specs:
        print(f"Creating {spec['name']}... ", end='')

        # Create design for this component
        design = Design(
            name=f"gallery_{spec['name'].lower()}",
            chip_size=(3e-3, 3e-3)
        )

        # Add component at center
        component = design.add_component(
            spec['class'],
            spec['name'],
            pos_x='0mm',
            pos_y='0mm',
            **spec['params']
        )

        designs.append({
            'design': design,
            'name': spec['name'],
            'description': spec['description'],
            'component': component
        })

        print("✓")

    print()
    print(f"Total components created: {len(designs)}")
    print()

    return designs


def render_gallery(designs):
    """Render all components in a grid layout."""

    n_components = len(designs)
    n_cols = 4
    n_rows = (n_components + n_cols - 1) // n_cols

    fig, axes = plt.subplots(n_rows, n_cols, figsize=(20, 5*n_rows), dpi=150)
    fig.suptitle('EDA-Q v4.0 Component Gallery', fontsize=20, fontweight='bold', y=0.995)

    # Flatten axes array
    if n_rows == 1:
        axes = axes.reshape(1, -1)
    axes_flat = axes.flatten()

    print("Rendering components...")

    for idx, design_info in enumerate(designs):
        ax = axes_flat[idx]
        design = design_info['design']
        name = design_info['name']
        desc = design_info['description']

        # Get geometry
        polygons_df = design.geometry.polygons

        if len(polygons_df) > 0:
            # Render geometry
            for layer_name in polygons_df['layer'].unique():
                layer_geoms = polygons_df[polygons_df['layer'] == layer_name]

                for _, row in layer_geoms.iterrows():
                    geom = row['geometry']

                    if geom.geom_type == 'Polygon':
                        coords = list(geom.exterior.coords)
                        coords_um = [(x*1e6, y*1e6) for x, y in coords]

                        from matplotlib.patches import Polygon as MPLPolygon

                        color = {
                            'base_metal': '#4A90E2',
                            'junction': '#E24A4A',
                            'airbridge': '#50C878'
                        }.get(layer_name, '#888888')

                        patch = MPLPolygon(
                            coords_um,
                            facecolor=color,
                            edgecolor='black' if not row['subtract'] else '#CCCCCC',
                            linewidth=0.5,
                            alpha=0.7 if not row['subtract'] else 0.3,
                            linestyle='-' if not row['subtract'] else '--'
                        )
                        ax.add_patch(patch)

        # Auto-scale
        if len(polygons_df) > 0:
            all_bounds = [geom.bounds for _, geom in polygons_df['geometry'].items()]
            all_bounds = list(all_bounds)

            if all_bounds:
                import numpy as np
                all_bounds = np.array(all_bounds)
                min_x = np.min(all_bounds[:, 0]) * 1e6
                min_y = np.min(all_bounds[:, 1]) * 1e6
                max_x = np.max(all_bounds[:, 2]) * 1e6
                max_y = np.max(all_bounds[:, 3]) * 1e6

                margin = 0.15
                width = max_x - min_x
                height = max_y - min_y

                if width > 0 and height > 0:
                    ax.set_xlim(min_x - width*margin, max_x + width*margin)
                    ax.set_ylim(min_y - height*margin, max_y + height*margin)

        ax.set_aspect('equal')
        ax.grid(True, alpha=0.2, linestyle=':')
        ax.set_title(f"{name}\n{desc}", fontsize=10, fontweight='bold')
        ax.set_xlabel('X (μm)', fontsize=8)
        ax.set_ylabel('Y (μm)', fontsize=8)
        ax.tick_params(labelsize=7)

        print(f"  [{idx+1}/{n_components}] {name} rendered")

    # Hide unused subplots
    for idx in range(n_components, len(axes_flat)):
        axes_flat[idx].axis('off')

    plt.tight_layout()

    return fig


def export_individual_gds(designs):
    """Export each component to individual GDS file."""

    print()
    print("Exporting to GDS...")

    failures = []
    for design_info in designs:
        design = design_info['design']
        name = design_info['name']

        filename = str(OUTPUT / f"gallery_{name.lower()}.gds")

        try:
            renderer = GDSRenderer(design, backend='gdstk')
            renderer.export(filename)
            print(f"  ✓ {filename}")
        except Exception as e:
            print(f"  ✗ {filename} - {e}")
            failures.append(filename)

    if failures:
        raise RuntimeError(f"GDS exports failed: {', '.join(failures)}")


def main():
    """Main execution."""

    # Create components
    designs = create_component_gallery()

    # Render gallery
    print()
    fig = render_gallery(designs)

    # Save gallery image
    print()
    print("Saving gallery image...")
    fig.savefig(str(OUTPUT / 'component_gallery.png'), dpi=300, bbox_inches='tight')
    fig.savefig(str(OUTPUT / 'component_gallery.pdf'), bbox_inches='tight')
    print("  ✓ component_gallery.png (300 DPI)")
    print("  ✓ component_gallery.pdf")

    # Export individual GDS
    export_individual_gds(designs)

    # Summary
    print()
    print("=" * 80)
    print("GALLERY GENERATION COMPLETE")
    print("=" * 80)
    print(f"Total components: {len(designs)}")
    print()
    print("Component categories:")
    categories = {
        'Qubits': ['Transmon', 'Xmon'],
        'Resonators': ['Resonator'],
        'Transmission Lines': ['CPW'],
        'Couplers': ['Coupler'],
        'Launchers': ['LaunchPad'],
        'Airbridges': ['AirBridge'],
        'Basic Shapes': ['Rectangle']
    }

    for category, components in categories.items():
        count = len([d for d in designs if d['name'] in components])
        print(f"  {category:20s}: {count} component(s)")

    print()
    print("Files generated:")
    print("  - component_gallery.png")
    print("  - component_gallery.pdf")
    print(f"  - {len(designs)} individual GDS files")
    print()
    print("=" * 80)

    # Show interactive plot
    print()
    print("Displaying interactive gallery...")
    print("Close the window to exit.")
    plt.show()


if __name__ == '__main__':
    main()
