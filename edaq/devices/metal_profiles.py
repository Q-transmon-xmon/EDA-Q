"""Functional Metal compositions; native pin names never imply capabilities."""

import math

from shapely import affinity
from shapely.geometry import LineString
from shapely.ops import unary_union

SQUID_POCKET_MODELS = ("TransmonPocket6", "TransmonPocketTeeth")


def squid_pocket(session, pocket):
    """Replace the selected pocket's single model JJ with a native two-gap SQUID loop.

    Both loop electrodes overlap their respective islands.  JJ gaps remain
    distinct conductors; two helper sheets record the nonlinear solver model.
    This is a geometric composition, with no fabrication or Ic calibration.
    """
    if pocket.identifier.removeprefix("metal.qubits.") not in SQUID_POCKET_MODELS:
        raise ValueError(f"SQUID composition requires one of {SQUID_POCKET_MODELS}")
    component = pocket.component
    p = component.parse_options()
    if abs(float(p.pad_gap) * session.scale - 30e-6) > 1e-12:
        raise ValueError("SQUID pocket profile requires a 30 um island gap")
    # In native local coordinates the two plate centres are 30 um apart.
    loop = session.create(
        "metal.qubits.SQUID_LOOP",
        name="__squid_fixture_" + component.name,
        options={
            "plate1_width": "10um",
            "plate1_height": "12um",
            "plate2_width": "10um",
            "plate2_height": "12um",
            "segment_a_length": "5um",
            "segment_a_width": "2um",
            "segment_b_length": "5um",
            "segment_b_width": "2um",
            "segment_c_width": "2um",
            "segment_d_length": "7um",
            "segment_d_width": "2um",
            "squid_gap": "6um",
            "JJ_gap": "1um",
        },
    )
    frame = session.design.qgeometry.tables["poly"]
    native = unary_union(list(frame[frame.component == loop.component.id].geometry))
    native = affinity.translate(native, xoff=-15e-6 / session.scale)
    # Rotate the horizontal native loop between the vertical Pocket islands.
    angle = float(p.orientation) + 90
    native = affinity.rotate(native, angle, origin=(0, 0))
    native = affinity.translate(native, xoff=float(p.pos_x), yoff=float(p.pos_y))
    session.design.delete_component(loop.component.name)
    junctions = session.design.qgeometry.tables["junction"]
    session.design.qgeometry.tables["junction"] = junctions[
        junctions.component != component.id
    ].copy()
    component.add_qgeometry("poly", {"squid_electrodes": native}, layer=p.layer, chip=p.chip)
    for index, y in enumerate((-4e-6, 4e-6)):
        sheet = LineString(
            [(-5e-6 / session.scale, y / session.scale), (-4e-6 / session.scale, y / session.scale)]
        )
        sheet = affinity.rotate(sheet, angle, origin=(0, 0))
        sheet = affinity.translate(sheet, xoff=float(p.pos_x), yoff=float(p.pos_y))
        component.add_qgeometry(
            "junction",
            {f"squid_jj_{index}": sheet},
            width=2e-6 / session.scale,
            layer=p.layer,
            chip=p.chip,
        )
    component._edaq_adapter = {
        "profile": "squid_pocket_v1",
        "native_parts": [pocket.identifier, loop.identifier],
        "single_junction_replaced": True,
        "junctions": 2,
        "loop_interior_local_m": [-3e-6, -10e-6, 3e-6, 1e-6],
        "loop_area_m2": 6e-6 * 11e-6,
        "qualification": "geometry_only",
        "critical_current_A": None,
    }


def pocket_targets(cell):
    """Return field access points from this profile's actual local dimensions."""
    if cell.identifier.removeprefix("metal.qubits.") not in SQUID_POCKET_MODELS:
        raise ValueError("No full control/flux profile registered for " + cell.identifier)
    p = cell.component.parse_options()
    scale = cell.session.scale
    x, y = float(p.pos_x) * scale, float(p.pos_y) * scale
    angle = math.radians(float(p.orientation))

    def pose(dx, dy):
        return x + dx * math.cos(angle) - dy * math.sin(angle), y + dx * math.sin(
            angle
        ) + dy * math.cos(angle)

    return {
        "drive": {
            "position": pose(-100e-6, -(float(p.pad_gap) + float(p.pad_height)) * scale / 2),
            "mechanism": "capacitive_projection",
        },
        "flux": {"position": pose(0, -4.5e-6), "mechanism": "inductive_projection"},
    }
