"""Junction energy participation from native HFSS eigenmode fields."""

import math

from edaq.interfaces.analysis import Quantity

from ._ansys_geometry import _required

_MU_0 = 1.25663706127e-6


def _scalar(fields):
    setup = "EDAQ : LastAdaptive"
    variation = ["Phase:=", "0deg"]
    fields.ClcEval(setup, variation)
    values = fields.GetTopEntryValue(setup, variation)
    if len(values) != 1 or not math.isfinite(value := float(values[0])):
        raise RuntimeError("HFSS returned an invalid field integral")
    return value


def _voltage_squared(fields, index, gap):
    components = []
    for component in ("Real", "Imag"):
        fields.CalcStack("clear")
        fields.EnterQty("E")
        fields.CalcOp(component)
        fields.CalcOp("Tangent")
        fields.CalcOp("Dot")
        fields.EnterLine(f"voltage_{index}_{gap}")
        fields.CalcOp("LineValue")
        fields.CalcOp("Integrate")
        components.append(_scalar(fields))
    return sum(v * v for v in components)


def _mode_epr(app, scene, outputs):
    inductive = [(i, p) for i, p in enumerate(scene.study.ports, 1) if p.inductance_h]
    if not inductive:
        return {}
    fields = app.ofieldsreporter
    domains = ["air", *(f"dielectric_{i}" for i in range(1, len(scene.dielectrics) + 1))]
    if scene.study.stack is not None:
        domains += [
            name
            for name, material in scene.conductor_material.items()
            if not material.get("perfect_conductor") and not material["kinetic_inductance_h_sq"]
        ]
    energies = {}
    for mode in range(1, scene.study.modes + 1):
        amplitudes = {
            str(i): ("1V_per_meter" if i == mode else "0V_per_meter", "0deg")
            for i in range(1, scene.study.modes + 1)
        }
        _required(
            app.edit_sources(amplitudes, eigenmode_stored_energy=False), f"select HFSS mode {mode}"
        )
        # Common 1/4 time-average phasor factor cancels in the energy ratio.
        magnetic = 0.0
        for domain in domains:
            fields.CalcStack("clear")
            fields.EnterQty("H")
            fields.EnterQty("H")
            fields.CalcOp("Conj")
            fields.CalcOp("Dot")
            fields.CalcOp("Real")
            fields.EnterVol(domain)
            fields.CalcOp("Integrate")
            magnetic += _MU_0 * _scalar(fields)
        kinetic = 0.0
        for name, film in scene.conductor_material.items():
            lk = film["kinetic_inductance_h_sq"]
            if lk:
                fields.CalcStack("clear")
                fields.EnterQty("Jsurf")
                fields.EnterQty("Jsurf")
                fields.CalcOp("Conj")
                fields.CalcOp("Dot")
                fields.CalcOp("Real")
                fields.EnterSurf(name)
                fields.CalcOp("Integrate")
                kinetic += lk * _scalar(fields)
        frequency = outputs[f"mode.{mode}.frequency"].value
        quality = outputs.get(f"mode.{mode}.quality_factor")
        # For complex f the inductor obeys |I|²=|V|²/(|2πf|² L²).
        omega = (
            2 * math.pi * math.hypot(frequency, frequency / (2 * quality.value) if quality else 0)
        )
        lumped = {}
        for i, p in inductive:
            gaps = 2 if p.second_gap_m else 1
            lumped[i] = sum(_voltage_squared(fields, i, gap) for gap in range(1, gaps + 1)) / (
                omega**2 * gaps * p.inductance_h
            )
        total = magnetic + kinetic + sum(lumped.values())
        if min(magnetic, kinetic) < 0 or total <= 0 or not math.isfinite(total):
            raise RuntimeError("HFSS eigenmode magnetic energy is invalid")
        for i, value in lumped.items():
            outputs[f"mode.{mode}.port.{i}.participation"] = Quantity(
                value / total, "dimensionless"
            )
        energies[str(mode)] = {
            "magnetic_field_j": magnetic / 4,
            "kinetic_sheet_j": kinetic / 4,
            "lumped_inductor_j": {str(i): value / 4 for i, value in lumped.items()},
        }
    return {
        "inductive_ports": {str(i): p.name for i, p in inductive},
        "port_inductances_h": {p.name: p.inductance_h for _, p in inductive},
        "epr_method": "HFSS line voltage, magnetic volume energy and kinetic sheet energy",
        "mode_energies": energies,
    }
