"""Build and solve native COMSOL models through MPh."""

import math
from importlib import import_module
from pathlib import Path
from tempfile import mkdtemp
from threading import RLock
from typing import Any

import numpy as np

from edaq.interfaces.analysis import BackendUnavailable, CalculationResult, Quantity

from ._comsol_geometry import _geometry, _loop_cuts
from ._results import _network
from ._scene import _port_elements, _scene

_LOCK = RLock()


def _mesh(comp, selections, scene, types):
    comp.mesh().create("mesh1")
    mesh = comp.mesh("mesh1")
    mesh.create("ftet1", "FreeTet")
    mesh.feature("ftet1").create("size1", "Size")
    size = mesh.feature("ftet1").feature("size1")
    size.set("hauto", types.JInt(1))
    size.set("custom", types.JBoolean(True))
    size.set("hmaxactive", types.JBoolean(True))
    size.set("hmax", types.JDouble(scene.study.max_element_m))
    if scene.study.min_element_m:
        size.set("hminactive", types.JBoolean(True))
        size.set("hmin", types.JDouble(scene.study.min_element_m))
    if scene.study.kind == "capacitance":
        for index, (name, polygon) in enumerate(scene.conductors.items(), 1):
            if name in scene.grounds:
                continue
            gaps = [
                polygon.distance(other)
                for neighbor, other in scene.conductors.items()
                if scene.conductor_nets[name] != scene.conductor_nets[neighbor]
                and abs(scene.conductor_z[name] - scene.conductor_z[neighbor]) < 1e-12
            ]
            maximum = scene.study.max_element_m
            width = 2 * polygon.area / polygon.length
            target = max(
                scene.study.min_element_m or 0,
                min(maximum / 12, width / 4, min(gaps, default=maximum) / 3),
            )
            tag = f"terminal{index}"
            mesh.feature("ftet1").create(tag, "Size")
            edge = mesh.feature("ftet1").feature(tag)
            edge.selection().geom("geom1", 2)
            edge.selection().named(selections[name])
            edge.set("custom", types.JBoolean(True))
            for key, value in (
                ("hmax", target),
                ("hmin", min(target, scene.study.min_element_m or target / 4)),
            ):
                edge.set(key + "active", types.JBoolean(True))
                edge.set(key, types.JDouble(value))
    mesh.run()


def _boundary(physics, tag, kind, ids, types):
    physics.create(tag, kind, 2)
    feature = physics.feature(tag)
    feature.selection().set(types.JArray(types.JInt)(sorted(set(ids))))
    return feature


def _values(model, expression, unit):
    values = np.atleast_1d(model.evaluate(expression, unit=unit))
    if not values.size or not np.all(np.isfinite(values)):
        raise RuntimeError(f"COMSOL returned no finite values for {expression}")
    return values


def _capacitance(model, comp, selections, scene, types, directory):
    comp.physics().create("es", "Electrostatics", "geom1")
    physics = comp.physics("es")
    physics.selection().named("medium")
    physics.prop("ShapeProperty").set("order_electricpotential", str(scene.study.order))
    physics.create("diel", "ChargeConservation", 3)
    physics.feature("diel").selection().named("medium")
    net_boundaries: dict[str, set[int]] = {}
    for name, net in scene.conductor_nets.items():
        net_boundaries.setdefault(net, set()).update(comp.selection(selections[name]).entities(2))
    for link in scene.links:
        net = scene.conductor_nets[scene.link_contacts[link.name][0]]
        net_boundaries[net].update(comp.selection(selections[link.name]).entities(2))
    outer = list(comp.selection("exterior").entities(2))
    grounded = {scene.conductor_nets[name] for name in scene.grounds}
    for name in grounded:
        outer.extend(net_boundaries[name])
    _boundary(physics, "ground", "Ground", outer, types)
    active = [name for name in net_boundaries if name not in grounded]
    if not active:
        raise ValueError("Capacitance needs at least one ungrounded conductor")
    java = model.java
    java.param().set("edaq_excitation", "1")
    for index, name in enumerate(active, 1):
        terminal = _boundary(physics, f"t{index}", "Terminal", net_boundaries[name], types)
        terminal.set("TerminalType", "Voltage")
        terminal.set("TerminalName", str(index))
        terminal.set("V0", f"if(edaq_excitation=={index},1[V],0[V])")
    java.study().create("std1")
    node = java.study("std1")
    node.create("stat", "Stationary")
    node.feature("stat").set("usestol", types.JBoolean(True))
    node.feature("stat").set("stol", str(scene.study.tolerance))
    outputs = {}
    fields = []
    for source in range(1, len(active) + 1):
        java.param().set("edaq_excitation", str(source))
        node.run()
        for destination in range(1, len(active) + 1):
            q = _values(model, f"es.Q0_{destination}", "C")
            outputs[f"C.{destination}.{source}"] = Quantity(float(q[-1].real), "F")
        if source <= scene.study.save_fields:
            filename = f"fields-source-{source}.mph"
            model.save(directory / filename)
            fields.append(filename)
    return outputs, {"conductors": active, "fields": fields}


def _integrate(comp, tag, selection, dim):
    comp.cpl().create(tag, "Integration")
    op = comp.cpl(tag)
    op.selection().geom("geom1", dim)
    op.selection().named(selection)


def _magnetostatic(model, comp, selections, scene, types, directory):
    # In current-free space H=-grad(Vm). The scalar potential jumps by one
    # ampere across a cut through the loop, as required by Ampere's law.
    comp.physics().create("mfnc", "MagnetostaticsNoCurrents", "geom1")
    physics = comp.physics("mfnc")
    physics.selection().named("medium")
    physics.prop("ShapeProperty").set("order_magneticscalarpotential", str(scene.study.order))
    ids = [
        int(i)
        for name in (
            *scene.conductors,
            *(p.name for p in scene.study.ports),
            *(link.name for link in scene.links),
        )
        for i in comp.selection(selections[name]).entities(2)
    ]
    _boundary(physics, "metal", "MagneticInsulation", ids, types)
    # The outer PEC excludes normal flux. Fix the additive potential gauge at
    # one corner without imposing a tangential magnetic field on the enclosure.
    comp.selection().create("gaugepoint", "Box")
    corner = comp.selection("gaugepoint")
    corner.set("entitydim", types.JInt(0))
    pad = scene.study.padding_m
    for key, lower in zip("xyz", (*scene.bounds[:2], scene.z_bounds[0]), strict=True):
        corner.set(key + "min", types.JDouble(lower - 1.001 * pad))
        corner.set(key + "max", types.JDouble(lower - 0.999 * pad))
    if len(corner.entities(0)) != 1:
        raise RuntimeError("COMSOL could not select the single magnetic potential reference point")
    physics.create("gauge", "ZeroMagneticScalarPotential", 0)
    physics.feature("gauge").selection().named("gaugepoint")
    kinetic_energy = ""
    for i, (name, material) in enumerate(scene.conductor_material.items(), 1):
        sheet_l = material["kinetic_inductance_h_sq"]
        if sheet_l:
            # Surface sheet current is the jump in tangential H rotated by 90 degrees.
            # Its London energy adds Ls |K|^2/2 to the scalar-potential functional.
            op = f"filmenergy{i}"
            _integrate(comp, op, selections[name], 2)
            bx, by = ("(up(Vmx)-down(Vmx))", "(up(Vmy)-down(Vmy))")
            ids = comp.selection(selections[name]).entities(2)
            weak = _boundary(physics, f"london{i}", "WeakContribution", ids, types)
            weak.set("weakExpression", f"{sheet_l}[H]*({bx}*test({bx})+{by}*test({by}))")
            kinetic_energy += f"+{op}({sheet_l}[H]*({bx}^2+{by}^2)/2)"
    cuts = _loop_cuts(scene)
    java = model.java
    for i, (_, _, sign) in cuts.items():
        java.param().set(f"Iloop{i}", "0[A]")
        jump = _boundary(
            physics,
            f"jump{i}",
            "MagneticScalarPotentialDiscontinuity",
            comp.selection(selections[("cut", i)]).entities(2),
            types,
        )
        jump.set("Vmd", f"({sign})*nz*Iloop{i}")
    _integrate(comp, "fieldenergy", "medium", 3)
    for i, surface in enumerate(scene.study.flux_surfaces, 1):
        _integrate(comp, f"flux{i}", selections[surface.name], 2)
    java.study().create("std1")
    node = java.study("std1")
    node.create("stat", "Stationary")
    node.feature("stat").set("usestol", types.JBoolean(True))
    node.feature("stat").set("stol", str(scene.study.tolerance))

    solve = node.run
    if kinetic_energy:
        node.createAutoSequences("sol")
        solution = java.sol("sol1")
        solution.feature("s1").feature("fc1").set("linsolver", "dDef")
        solve = solution.runAll

    def energy(sources):
        for i in cuts:
            java.param().set(f"Iloop{i}", "1[A]" if i in sources else "0[A]")
        solve()
        return float(_values(model, "fieldenergy(mfnc.Wm)" + kinetic_energy, "J")[-1].real)

    outputs, fields, self_energies = {}, [], {}
    for i in cuts:
        self_energies[i] = energy((i,))
        if self_energies[i] <= 0:
            raise RuntimeError("COMSOL loop excitation produced no magnetic energy")
        outputs[f"L.{i}.{i}"] = Quantity(2 * self_energies[i], "H")
        for k in range(1, len(scene.study.flux_surfaces) + 1):
            outputs[f"flux.{k}.{i}"] = Quantity(
                float(_values(model, f"flux{k}(mfnc.Bz)", "Wb")[-1].real), "Wb"
            )
        if i <= scene.study.save_fields:
            filename = f"fields-source-{i}.mph"
            model.save(directory / filename)
            fields.append(filename)
    for i in cuts:
        for j in range(1, i):
            mutual = energy((i, j)) - self_energies[i] - self_energies[j]
            outputs[f"L.{i}.{j}"] = outputs[f"L.{j}.{i}"] = Quantity(mutual, "H")
    return outputs, {
        "fields": fields,
        "current_sheets": [p.name for p in scene.study.ports],
        "flux_surfaces": [s.name for s in scene.study.flux_surfaces],
        "magnetic_model": "oriented 1 A scalar-potential cuts with London surface energy for inductive films",
    }


def _rf_metals(comp, physics, selections, scene, types):
    stored = ""
    for i, (name, material) in enumerate(scene.conductor_material.items(), 1):
        ids = comp.selection(selections[name]).entities(2)
        sheet_l = material["kinetic_inductance_h_sq"]
        if sheet_l:
            # -i*omega*Js = -Et/Ls in the electromagnetic wave weak equation.
            feature = _boundary(physics, f"film{i}", "WeakContribution", ids, types)
            feature.set(
                "weakExpression",
                f"-mu0_const*(emw.Ex*test(emw.tEdepx)+emw.Ey*test(emw.tEdepy))/({sheet_l}[H])",
            )
            if scene.study.kind == "eigenmode":
                _integrate(comp, f"filmenergy{i}", selections[name], 2)
                stored += (
                    f"+filmenergy{i}((abs(emw.Ex)^2+abs(emw.Ey)^2)"
                    f"/(4*abs(2*pi*freq)^2*{sheet_l}[H]))"
                )
        elif scene.study.stack is None or material.get("perfect_conductor"):
            _boundary(physics, f"metal{i}", "PerfectElectricConductor", ids, types)
        else:
            feature = _boundary(physics, f"film{i}", "TransitionBoundaryCondition", ids, types)
            feature.set("d", f"{material['thickness_m']}[m]")
            _bulk_metal(feature, material["conductivity_s_m"])
    for i, link in enumerate(scene.links, 1):
        ids = comp.selection(selections[link.name]).entities(2)
        feature = _boundary(physics, f"bond{i}", "Impedance", ids, types)
        _bulk_metal(feature, link.conductivity_s_m)
    return stored


def _bulk_metal(feature, sigma):
    for key, value in (("epsilonr", "1"), ("murbnd", "1"), ("sigmabnd", f"{sigma}[S/m]")):
        feature.set(f"{key}_mat", "userdef")
        feature.set(key, value)


def _rf(model, comp, selections, scene, types, directory):
    study = scene.study
    comp.physics().create("emw", "ElectromagneticWaves", "geom1")
    physics = comp.physics("emw")
    physics.selection().named("medium")
    physics.prop("ShapeProperty").set("order_electricfield", str(study.order))
    kinetic_energy = _rf_metals(comp, physics, selections, scene, types)
    if study.boundary == "absorbing":
        _boundary(physics, "outer", "Scattering", comp.selection("exterior").entities(2), types)
    ports: list[tuple[Any, Any]] = []
    for i, p in enumerate(study.ports, 1):
        length = math.dist(p.signal_m, p.reference_m)
        direction = types.JArray(types.JDouble)(
            [*((b - a) / length for a, b in zip(p.signal_m, p.reference_m, strict=True)), 0.0]
        )
        if study.kind == "eigenmode" and p.capacitance_f:
            # Couple one circuit voltage to the entire port. A local parallel LC
            # impedance at each point of a sheet admits unphysical patch modes.
            _integrate(comp, f"loadvoltage{i}", selections[p.name], 2)
            dx, dy = direction[0], direction[1]
            voltage = f"(loadvoltage{i}(({dx})*emw.Ex+({dy})*emw.Ey)/({p.width_m}[m]))"
            # Expand -i*omega*Y before assembly to obtain a polynomial
            # eigenproblem, including a well-defined coefficient at omega=0.
            coeffs = [f"(2*pi*freq)^2*{p.capacitance_f}[F]"]
            if p.inductance_h:
                coeffs.append(f"-1/({p.inductance_h}[H])")
            if p.resistance_ohm:
                coeffs.append(f"-i*2*pi*freq/({p.resistance_ohm}[ohm])")
            feature = _boundary(
                physics,
                f"load{i}",
                "WeakContribution",
                comp.selection(selections[p.name]).entities(2),
                types,
            )
            feature.set(
                "weakExpression",
                f"mu0_const*({'+'.join(coeffs)})*{voltage}"
                f"*(({dx})*test(emw.tEdepx)+({dy})*test(emw.tEdepy))/({p.width_m}[m])",
            )
            continue
        if study.kind == "driven" and p.inductance_h == p.capacitance_f == 0:
            feature = _boundary(
                physics,
                f"port{i}",
                "LumpedPort",
                comp.selection(selections[p.name]).entities(2),
                types,
            )
            if p.second_gap_m:
                gaps = [selections[p.name], selections[("gap", p.name)]]
                feature.selection().set(
                    types.JArray(types.JInt)(
                        [int(b) for gap in gaps for b in comp.selection(gap).entities(2)]
                    )
                )
                feature.set("PortType", "MultiElementUniform")
                for j, (element, gap) in enumerate(zip(_port_elements(p), gaps, strict=True), 1):
                    child = feature.feature(f"ue{j}")
                    child.selection().named(gap)
                    dist = math.dist(element.signal_m, element.reference_m)
                    vector = [
                        (b - a) / dist
                        for a, b in zip(element.signal_m, element.reference_m, strict=True)
                    ]
                    child.set("ahUniformElement", types.JArray(types.JDouble)([*vector, 0]))
            else:
                feature.set("PortType", "UserDefined")
            feature.set("PortName", str(len(ports) + 1))
            feature.set("Zref", f"{p.resistance_ohm}[ohm]")
            ports.append((p, feature))
        else:
            feature = _boundary(
                physics,
                f"load{i}",
                "LumpedElement",
                comp.selection(selections[p.name]).entities(2),
                types,
            )
            feature.set("PortType", "UserDefined")
            if p.inductance_h and not p.resistance_ohm:
                feature.set("LumpedElementType", "LCparallel" if p.capacitance_f else "Inductor")
                feature.set("Lelement", f"{p.inductance_h}[H]")
                if p.capacitance_f:
                    feature.set("Celement", f"{p.capacitance_f}[F]")
            else:
                feature.set("LumpedElementType", "UserDefinedImpedance")
            admittance = []
            if p.resistance_ohm:
                admittance.append(f"1/({p.resistance_ohm}[ohm])")
            if p.inductance_h:
                admittance.append(f"1/(2*pi*i*freq*{p.inductance_h}[H])")
            if p.capacitance_f:
                admittance.append(f"2*pi*i*freq*{p.capacitance_f}[F]")
            if p.resistance_ohm or not p.inductance_h:
                feature.set("Zelement", f"1/({'+'.join(admittance)})")
        if not p.second_gap_m:
            feature.set("hPort", f"{length}[m]")
            feature.set("wPort", f"{p.width_m}[m]")
            feature.set("ahPort", direction)
    java = model.java
    java.study().create("std1")
    node = java.study("std1")
    outputs: dict[str, Quantity] = {}
    evidence: dict[str, Any] = {}
    if study.kind == "eigenmode":
        node.create("eig", "Eigenfrequency")
        step = node.feature("eig")
        step.set("neigs", str(study.modes + 8))
        step.set("shift", f"{study.target_hz}[Hz]")
        step.set("neigsactive", types.JBoolean(True))
        step.set("shiftactive", types.JBoolean(True))
        inductive = [(i, p) for i, p in enumerate(study.ports, 1) if p.inductance_h]
        if inductive:
            _integrate(comp, "fieldenergy", "medium", 3)
            evidence["inductive_ports"] = {str(i): p.name for i, p in inductive}
            evidence["port_inductances_h"] = {p.name: p.inductance_h for _, p in inductive}
            for i, p in inductive:
                _integrate(comp, f"voltage{i}", selections[p.name], 2)
        node.run()
        eigenfrequencies = _values(model, "freq", "Hz")
        modes = sorted(
            (i for i, f in enumerate(eigenfrequencies) if f.real > study.target_hz * 1e-3),
            key=lambda i: abs(eigenfrequencies[i].real - study.target_hz),
        )[: study.modes]
        if len(modes) != study.modes:
            raise RuntimeError("COMSOL returned fewer nonzero RF modes than requested")
        evidence["solution_indices"] = [int(i) + 1 for i in modes]
        if inductive:
            field_energy = _values(model, "fieldenergy(emw.Wmav)" + kinetic_energy, "J").real
            junction_energies = {}
            for j, p in inductive:
                length = math.dist(p.signal_m, p.reference_m)
                dx, dy = ((b - a) / length for a, b in zip(p.signal_m, p.reference_m, strict=True))
                voltage = _values(
                    model, f"voltage{j}(({dx})*emw.Ex+({dy})*emw.Ey)/({p.width_m}[m])", "V"
                )
                junction_energies[j] = abs(voltage / (2 * np.pi * eigenfrequencies)) ** 2 / (
                    4 * p.inductance_h
                )
            magnetic_energy = field_energy + sum(junction_energies.values())
            for mode, k in enumerate(modes, 1):
                if magnetic_energy[k] <= 0:
                    raise RuntimeError("COMSOL returned nonpositive stored magnetic energy")
                for j, energy in junction_energies.items():
                    outputs[f"mode.{mode}.port.{j}.participation"] = Quantity(
                        float(energy[k] / magnetic_energy[k]), "dimensionless"
                    )
        for index, i in enumerate(modes, 1):
            frequency = eigenfrequencies[i]
            outputs[f"mode.{index}.frequency"] = Quantity(float(frequency.real), "Hz")
            if frequency.imag:
                outputs[f"mode.{index}.quality_factor"] = Quantity(
                    abs(float(frequency.real / (2 * frequency.imag))), "dimensionless"
                )
    else:
        if not ports:
            raise ValueError("COMSOL driven study needs a purely resistive excitation port")
        node.create("freq", "Frequency")
        step = node.feature("freq")
        step.set("plist", " ".join(f"{v}[Hz]" for v in study.frequencies_hz))
        step.set("usestol", types.JBoolean(True))
        step.set("stol", str(study.tolerance))
        dimensions = (len(study.frequencies_hz), len(ports), len(ports))
        scattering = np.empty(dimensions, dtype=complex)
        fields = []
        for i, (_, port) in enumerate(ports, 1):
            for _, item in ports:
                item.set("PortExcitation", "off")
            port.set("PortExcitation", "on")
            node.run()
            frequencies = _values(model, "freq", "Hz")
            if frequencies.shape != (len(study.frequencies_hz),) or not np.allclose(
                frequencies, study.frequencies_hz, rtol=1e-8, atol=1e-3
            ):
                raise RuntimeError("COMSOL returned an incomplete frequency sweep")
            for j in range(1, len(ports) + 1):
                data = _values(model, f"emw.S{j}{i}", "1")
                if len(data) != len(frequencies):
                    raise RuntimeError("COMSOL returned an incomplete scattering matrix")
                scattering[:, j - 1, i - 1] = data
            if i <= study.save_fields:
                filename = f"fields-source-{i}.mph"
                model.save(directory / filename)
                fields.append(filename)
        physical_ports = [port for port, _ in ports]
        outputs = _network(study, study.frequencies_hz, scattering, physical_ports)
        evidence.update(ports=[p.name for p in physical_ports], fields=fields)
    return outputs, evidence


class COMSOLBackend:
    """Native COMSOL RF and electrostatic studies with saved MPH projects."""

    name = "comsol"
    operations = frozenset({"electromagnetics.solve"})
    studies = frozenset({"capacitance", "driven", "eigenmode", "magnetostatic", "inductance"})

    def __init__(self, output_directory, *, version=None, cores=2):
        self.directory = Path(output_directory).resolve()
        self.version = version
        self.cores = cores
        if type(cores) is not int or cores < 1:
            raise ValueError("COMSOL requires a positive core count")

    def evaluate(self, request):
        """Build a COMSOL model, resolve the requested study, and save solver evidence."""
        scene = _scene(request)
        if scene.study.kind not in self.studies:
            raise ValueError(f"COMSOL setup does not implement {scene.study.kind!r}")
        for p in scene.study.ports:
            if p.second_gap_m and (
                scene.study.kind != "driven" or p.inductance_h or p.capacitance_f
            ):
                raise BackendUnavailable(
                    "COMSOL multi-element CPW requires a driven measurement port"
                )
        if (
            scene.study.kind in {"capacitance", "magnetostatic", "inductance"}
            and scene.study.boundary != "pec"
        ):
            raise ValueError("COMSOL static studies require a PEC enclosure")
        if scene.study.wave_ports:
            raise BackendUnavailable("Wave ports currently require Palace")
        if scene.study.backend_options or scene.study.adaptive_passes or scene.study.mesh_boxes:
            raise ValueError("COMSOL does not support the requested overrides or mesh refinement")
        try:
            mph = import_module("mph")
            types = import_module("jpype.types")
        except ImportError as exc:
            raise BackendUnavailable("Install edaq[comsol] and COMSOL Multiphysics") from exc
        self.directory.mkdir(parents=True, exist_ok=True)
        directory = Path(mkdtemp(prefix=f"{request.identity[:12]}-", dir=self.directory))
        with _LOCK:
            try:
                client = mph.start(cores=self.cores, version=self.version)
            except (RuntimeError, OSError, LookupError) as exc:
                raise BackendUnavailable(f"Could not start COMSOL: {exc}") from exc
            model = client.create("EDAQ")
            try:
                comp, selections = _geometry(model.java, scene, types)
                _mesh(comp, selections, scene, types)
                model.save(directory / "prepared.mph")
                execute = {
                    "capacitance": _capacitance,
                    "magnetostatic": _magnetostatic,
                    "inductance": _magnetostatic,
                }.get(scene.study.kind, _rf)
                outputs, evidence = execute(model, comp, selections, scene, types, directory)
                model.save(directory / "solution.mph")
            finally:
                client.remove(model)
        evidence.update(
            directory=str(directory),
            project="solution.mph",
            version=client.version,
            study=scene.study.kind,
            request_id=request.identity,
        )
        if any(not math.isfinite(v.value) for v in outputs.values()):
            raise RuntimeError("COMSOL produced nonfinite outputs")
        return CalculationResult(request.identity, request.context, outputs, self.name, evidence)
