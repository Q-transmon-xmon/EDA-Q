"""HFSS modal wave ports and parallel lumped gap excitations."""

from importlib import import_module

from edaq.interfaces.analysis import Quantity

from ._ansys_geometry import _mm, _outer_bounds, _polygon, _required
from ._results import _network
from ._scene import _port_elements, _sheet


def _assign_ports(app, scene):
    study = scene.study
    measured = []
    for i, port in enumerate(study.ports, 1):
        branches = _port_elements(port)
        names = []
        for j, branch in enumerate(branches, 1):
            name = f"P{i}" if len(branches) == 1 else f"P{i}G{j}"
            z = scene.port_z[port.name]
            sheet = _polygon(app.modeler, _sheet(branch).exterior, f"sheet_{name}", z)
            line = [_mm((*point, z)) for point in (branch.signal_m, branch.reference_m)]
            if study.kind == "driven" and not (port.inductance_h or port.capacitance_f):
                _required(
                    app.lumped_port(
                        sheet.name,
                        integration_line=line,
                        impedance=port.resistance_ohm * len(branches),
                        name=name,
                    ),
                    f"assign lumped gap of {port.name}",
                )
                names.append(name)
            else:
                _required(
                    app.assign_lumped_rlc_to_sheet(
                        sheet.name,
                        start_direction=line,
                        name=name,
                        resistance=port.resistance_ohm * len(branches) or None,
                        inductance=port.inductance_h * len(branches) or None,
                        capacitance=port.capacitance_f / len(branches) or None,
                    ),
                    f"assign lumped element {port.name}",
                )
                if study.kind == "eigenmode" and port.inductance_h:
                    _required(
                        app.modeler.create_polyline(line, name=f"voltage_{i}_{j}", non_model=True),
                        f"create voltage integration line {port.name}",
                    )
        if names:
            measured.append((port, names))
    for i, wave in enumerate(study.wave_ports, 1):
        bounds = _outer_bounds(scene)
        a, b, z, c, d, top = bounds
        if wave.side in {"left", "right"}:
            x = a if wave.side == "left" else c
            corners = [(x, b, z), (x, d, z), (x, d, top), (x, b, top)]
        else:
            y = b if wave.side == "bottom" else d
            corners = [(a, y, z), (c, y, z), (c, y, top), (a, y, top)]
        name = f"W{i}"
        sheet = _required(
            app.modeler.create_polyline(
                [_mm(p) for p in corners],
                name=f"sheet_{name}",
                close_surface=True,
                cover_surface=True,
            ),
            "create wave-port cross section",
        )
        voltage_line = [
            _mm((*p, scene.port_z[wave.name])) for p in (wave.signal_m, wave.reference_m)
        ]
        lines = (
            [[[]] * (wave.mode - 1) + [point] for point in voltage_line]
            if wave.mode > 1
            else voltage_line
        )
        _required(
            app.wave_port(
                sheet.name,
                integration_line=lines,
                modes=wave.mode,
                name=name,
                deembed=wave.deembed_m * 1000,
                renormalize=False,
                characteristic_impedance="Zpv",
            ),
            f"assign wave port {wave.name}",
        )
        measured.append((wave, [f"{name}:{wave.mode}"]))
    return measured


def _terminal_network(network, measured):
    """Keep requested modes and parallel-connect CPW gaps with equal voltage and summed currents."""
    circuit = import_module("skrf.circuit").Circuit

    ids = []
    names = [n.removesuffix(":1") for n in network.port_names]
    for _, branches in measured:
        ids.append([names.index(n.removesuffix(":1")) for n in branches])
    selected = [idx for group in ids for idx in group]
    reduced = network.subnetwork(selected) if selected != list(range(network.nports)) else network
    if all(len(group) == 1 for group in ids):
        return reduced
    # Connect each native gap port to the ideal node of its parent terminal.
    nodes = []
    cursor = 0
    for i, ((port, _), group) in enumerate(zip(measured, ids, strict=True)):
        z0 = port.resistance_ohm if hasattr(port, "resistance_ohm") else reduced.z0[:, cursor]
        external = circuit.Port(reduced.frequency, f"terminal{i}", z0)
        nodes.append([(external, 0), *((reduced, k) for k in range(cursor, cursor + len(group)))])
        cursor += len(group)
    return circuit(nodes).network


def _driven_results(app, study, directory, measured):
    rf = import_module("skrf")
    count = sum(len(branches) for port, branches in measured if not hasattr(port, "mode"))
    count += sum(w.mode for w in study.wave_ports)
    path = directory / f"network.s{count}p"
    _required(
        app.export_touchstone("EDAQ", "Frequencies", str(path), gamma_impedance_comments=True),
        "export HFSS Touchstone",
    )
    native = rf.Network(path)
    if native.nports != count or not native.port_names:
        raise RuntimeError("HFSS Touchstone omitted native ports or mode labels")
    network = _terminal_network(native, measured)
    ports = [port for port, _ in measured]
    outputs = _network(study, network.f, network.s, ports, references=network.z0)
    for i, (port, _) in enumerate(measured, 1):
        if hasattr(port, "mode"):
            for j, z in enumerate(network.z0[:, i - 1], 1):
                outputs[f"point.{j}.reference.{i}.real"] = Quantity(float(z.real), "ohm")
                outputs[f"point.{j}.reference.{i}.imag"] = Quantity(float(z.imag), "ohm")
    return outputs, {
        "touchstone": path.name,
        "ports": [p.name for p in ports],
        "native_port_groups": {p.name: ng for p, ng in measured},
    }
