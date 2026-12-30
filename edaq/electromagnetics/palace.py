"""Palace solver integration with native JSON, Gmsh, CSV and field artifacts."""

import cmath
import csv
import json
import math
import subprocess
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import numpy as np

from edaq.interfaces.analysis import (
    BackendUnavailable,
    CalculationRequest,
    CalculationResult,
    Quantity,
)

from ._mesh import _mesh
from ._results import _network
from ._scene import _SIDE, _port_elements, _scene

_TYPES = {
    "eigenmode": "Eigenmode",
    "driven": "Driven",
    "capacitance": "Electrostatic",
    "inductance": "Magnetostatic",
    "magnetostatic": "Magnetostatic",
}


def _config(scene, groups):
    study = scene.study
    options = study.backend_options
    if options.keys() - {"palace"}:
        raise ValueError("Palace native options must use the 'palace' namespace")
    config: dict[str, Any] = {
        "Problem": {"Type": _TYPES[study.kind], "Output": "results"},
        "Model": {
            "Mesh": "geometry.msh",
            "L0": 1e-3,
            "Refinement": (
                {
                    "MaxIts": study.adaptive_passes,
                    "Tol": study.tolerance,
                    "SaveAdaptIterations": False,
                }
                if study.adaptive_passes
                else {}
            ),
        },
        "Domains": {
            "Materials": [
                {"Attributes": [groups["air"]], "Permittivity": 1.0, "Permeability": 1.0},
                *[
                    {
                        "Attributes": [
                            (
                                groups["dielectrics"][body.name]
                                if "dielectrics" in groups
                                else groups[body.name]
                            )
                        ],
                        "Permittivity": body.relative_permittivity,
                        "Permeability": 1.0,
                        "LossTan": body.loss_tangent,
                    }
                    for body in scene.dielectrics
                ],
            ]
        },
        "Boundaries": {},
        "Solver": {"Order": study.order, "Linear": {"Tol": study.tolerance, "MaxIts": 1000}},
    }
    boundaries = config["Boundaries"]
    solver = config["Solver"]
    if study.mesh_boxes and study.kind != "capacitance":
        config["Model"]["Refinement"]["Boxes"] = [
            {
                "Levels": box.levels,
                "BoundingBoxMin": [v * 1e3 for v in box.lower_m],
                "BoundingBoxMax": [v * 1e3 for v in box.upper_m],
            }
            for box in study.mesh_boxes
        ]
    outer = groups["outer"]
    pids = groups["ports"]
    if study.kind == "capacitance":
        nets = groups.get("nets", {name: [tag] for name, tag in groups["conductors"].items()})
        terminals = [tags for name, tags in nets.items() if name not in scene.grounds]
        if not terminals:
            raise ValueError("Capacitance needs at least one ungrounded conductor")
        ground_tags = [tag for name, tags in nets.items() if name in scene.grounds for tag in tags]
        boundaries["Ground"] = {"Attributes": [outer, *ground_tags]}
        boundaries["Terminal"] = [
            {"Index": i, "Attributes": tags} for i, tags in enumerate(terminals, 1)
        ]
        solver["Electrostatic"] = {"Save": study.save_fields}
    elif study.kind in {"magnetostatic", "inductance"}:
        if study.boundary != "pec":
            raise ValueError("Palace magnetostatics needs a magnetic insulation enclosure")
        _metal_boundaries(scene, groups, boundaries, magnetic=True)
        boundaries.setdefault("PEC", {"Attributes": []})["Attributes"].append(outer)
        boundaries["SurfaceCurrent"] = [
            {"Index": i, "Attributes": [pids[p.name]], "Direction": _axis(p)}
            for i, p in enumerate(study.ports, 1)
        ]
        solver["Magnetostatic"] = {"Save": study.save_fields}
        solver["Linear"].update(Type="AMS", KSPType="CG")
        if study.flux_surfaces:
            boundaries["Postprocessing"] = {
                "SurfaceFlux": [
                    {
                        "Index": i,
                        "Attributes": [groups["flux_surfaces"][surface.name]],
                        "Type": "Magnetic",
                        "Center": [0.0, 0.0, scene.flux_z * 1e3 - 1.0],
                    }
                    for i, surface in enumerate(study.flux_surfaces, 1)
                ]
            }
    else:
        _metal_boundaries(scene, groups, boundaries, magnetic=False)
        boundary = "PEC" if study.boundary == "pec" else "Absorbing"
        boundaries.setdefault(boundary, {"Attributes": []})["Attributes"].append(outer)
        if study.ports:
            measuring = [
                p
                for p in study.ports
                if p.resistance_ohm and not (p.inductance_h or p.capacitance_f)
            ]
            names = {p.name for p in measuring}
            boundaries["LumpedPort"] = [
                {
                    "Index": i,
                    **_lumped_elements(p, groups),
                    "R": p.resistance_ohm,
                    "L": p.inductance_h,
                    "C": p.capacitance_f,
                    **({"Excitation": i} if study.kind == "driven" and p.name in names else {}),
                }
                for i, p in enumerate(study.ports, 1)
            ]
        if study.kind == "eigenmode":
            solver["Eigenmode"] = {
                "Target": study.target_hz / 1e9,
                "N": study.modes,
                "Tol": study.tolerance,
                "Save": study.save_fields,
            }
        else:
            if study.wave_ports:
                boundaries["WavePort"] = []
                for index, port in enumerate(study.wave_ports, len(study.ports) + 1):
                    axis, edge = _SIDE[port.side]
                    path = [
                        [x * 1e3, y * 1e3, scene.port_z[port.name] * 1e3]
                        for x, y in (port.signal_m, port.reference_m)
                    ]
                    for endpoint in path:
                        endpoint[axis] = scene.bounds[edge] * 1e3
                    boundaries["WavePort"].append(
                        {
                            "Index": index,
                            "Attributes": [groups["wave_ports"][port.name]],
                            "Excitation": index,
                            "Mode": port.mode,
                            "Offset": port.deembed_m * 1e3,
                            "VoltagePath": path,
                        }
                    )
            f = tuple(v / 1e9 for v in study.frequencies_hz)
            solver["Driven"] = {
                "Samples": [{"Type": "Point", "Freq": list(f), "SaveStep": study.save_fields}],
            }
    _merge(config, options.get("palace", {}))
    return config


def _metal_boundaries(scene, groups, boundaries, *, magnetic):
    pec = []
    for name, tag in groups["conductors"].items():
        material = scene.conductor_material[name]
        kinetic = material.get("kinetic_inductance_h_sq", 0.0)
        if kinetic:
            kind, field = (
                ("Superconductor", "KineticInductance") if magnetic else ("Impedance", "Ls")
            )
            boundaries.setdefault(kind, []).append({"Attributes": [tag], field: kinetic})
        elif not magnetic and scene.study.stack is not None and material.get("conductivity_s_m"):
            boundaries.setdefault("Conductivity", []).append(
                {
                    "Attributes": [tag],
                    "Conductivity": material["conductivity_s_m"],
                    "Thickness": material["thickness_m"] * 1e3,
                }
            )
        else:
            pec.append(tag)
    for link in scene.links:
        tag = groups["links"][link.name]
        if magnetic:
            pec.append(tag)
        else:
            boundaries.setdefault("Conductivity", []).append(
                {
                    "Attributes": [tag],
                    "Conductivity": link.conductivity_s_m,
                }
            )
    if pec:
        boundaries["PEC"] = {"Attributes": pec}


def _lumped_elements(port, groups):
    primary = {"Attributes": [groups["ports"][port.name]], "Direction": _axis(port)}
    if port.second_gap_m is None:
        return primary
    return {
        "Elements": [
            primary,
            {
                "Attributes": [groups["second_port_sheets"][port.name]],
                "Direction": _axis(_port_elements(port)[1]),
            },
        ]
    }


def _axis(port):
    dx, dy = (b - a for a, b in zip(port.signal_m, port.reference_m, strict=True))
    distance = math.hypot(dx, dy)
    return [dx / distance, dy / distance, 0.0]


def _merge(base, overrides):
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        elif key not in base:
            base[key] = value
        else:
            raise ValueError(f"Native Palace options cannot replace generated field {key!r}")


def _read_table(path):
    with path.open(newline="", encoding="utf-8-sig") as file:
        records = csv.reader(file)
        headers = tuple(name.strip() for name in next(records, []))
        rows = [[float(v) for v in record] for record in records if record]
    if not headers or not rows or any(len(row) != len(headers) for row in rows):
        raise ValueError(f"Incomplete Palace result {path.name}")
    return headers, rows


def _results(directory, study, groups):
    root = directory / "results"
    filename = {
        "eigenmode": "eig.csv",
        "driven": "port-S.csv",
        "capacitance": "terminal-C.csv",
        "inductance": "terminal-M.csv",
        "magnetostatic": "terminal-M.csv",
    }[study.kind]
    headers, rows = _read_table(root / filename)
    outputs = {}
    tables = {}
    for path in sorted(root.rglob("*.csv")):
        tables[path.relative_to(root).as_posix()] = path.relative_to(directory).as_posix()
    labels: dict[str, Any] = {}
    if study.kind == "eigenmode":
        fcol = headers.index("Re{f} (GHz)")
        qcol = next((i for i, h in enumerate(headers) if h == "Q" or h.startswith("Q ")), None)
        modes = [row for row in rows if math.isfinite(row[fcol]) and row[fcol] > 0]
        modes.sort(key=lambda row: abs(row[fcol] * 1e9 - study.target_hz))
        modes = modes[: study.modes]
        if len(modes) != study.modes:
            raise RuntimeError("Palace returned incomplete or invalid eigenmodes")
        labels["solution_indices"] = [int(row[0]) for row in modes]
        for index, row in enumerate(modes, 1):
            outputs[f"mode.{index}.frequency"] = Quantity(row[fcol] * 1e9, "Hz")
            if qcol is not None and math.isfinite(row[qcol]):
                outputs[f"mode.{index}.quality_factor"] = Quantity(row[qcol], "dimensionless")
        inductive = [(i, port) for i, port in enumerate(study.ports, 1) if port.inductance_h]
        if inductive:
            epr_headers, epr_rows = _read_table(root / "port-EPR.csv")
            epr_by_mode = {row[0]: row for row in epr_rows}
            if len(epr_by_mode) != len(epr_rows) or any(row[0] not in epr_by_mode for row in modes):
                raise ValueError("Palace EPR rows do not align with the eigenmode results")
            labels["inductive_ports"] = {str(i): port.name for i, port in inductive}
            labels["port_inductances_h"] = {port.name: port.inductance_h for _, port in inductive}
            for i, _ in inductive:
                column = epr_headers.index(f"p[{i}]")
                for mode, row in enumerate(modes, 1):
                    # Palace encodes current orientation in the sign of its native
                    # EPR. The quartic Josephson model consumes an energy fraction.
                    signed = epr_by_mode[row[0]][column]
                    outputs[f"mode.{mode}.port.{i}.participation"] = Quantity(
                        abs(signed), "dimensionless"
                    )
                    outputs[f"mode.{mode}.port.{i}.signed_participation"] = Quantity(
                        signed, "dimensionless"
                    )
    elif study.kind in {"capacitance", "inductance", "magnetostatic"}:
        unit = "F" if study.kind == "capacitance" else "H"
        stem = "C" if unit == "F" else "L"
        if unit == "F":
            names = [
                name
                for name in groups.get("nets", groups["conductors"])
                if name not in groups["grounds"]
            ]
            labels["conductors"] = names
        else:
            names = [port.name for port in study.ports]
            labels["current_sheets"] = names
        size = len(names)
        if len(rows) != size or len(headers) != size + 1:
            raise ValueError(f"Palace {stem} matrix is not square")
        field = "C" if unit == "F" else "M"
        if list(headers[1:]) != [f"{field}[i][{i}] ({unit})" for i in range(1, size + 1)]:
            raise ValueError(f"Unexpected Palace {field} columns or units")
        for i, row in enumerate(rows, 1):
            if row[0] != i:
                raise ValueError(f"Unexpected Palace {field} row order")
            for j, v in enumerate(row[1:], 1):
                outputs[f"{stem}.{i}.{j}"] = Quantity(v, unit)
        if study.flux_surfaces:
            flux_headers, flux_rows = _read_table(root / "surface-F.csv")
            current_headers, current_rows = _read_table(root / "terminal-I.csv")
            if any(
                [row[0] for row in table] != list(range(1, size + 1))
                for table in (flux_rows, current_rows)
            ):
                raise ValueError("Palace flux rows do not align with the current sources")
            current_column = current_headers.index("I_inc[i] (A)")
            currents = [row[current_column] for row in current_rows]
            if any(not math.isfinite(value) or value == 0 for value in currents):
                raise ValueError("Palace returned an invalid reference current")
            labels["flux_surfaces"] = [surface.name for surface in study.flux_surfaces]
            for i, _ in enumerate(study.flux_surfaces, 1):
                column = flux_headers.index(f"Φ_mag[{i}] (Wb)")
                for source, (row, current) in enumerate(zip(flux_rows, currents, strict=True), 1):
                    outputs[f"flux.{i}.{source}"] = Quantity(row[column] / current, "Wb")
    else:
        measured = [
            (i, p)
            for i, p in enumerate(study.ports, 1)
            if p.resistance_ohm and not (p.inductance_h or p.capacitance_f)
        ]
        waves = list(enumerate(study.wave_ports, len(study.ports) + 1))
        indices = [index for index, _ in measured] + [index for index, _ in waves]
        ports = [port for _, port in measured] + [port for _, port in waves]
        labels["ports"] = [p.name for p in ports]
        s = np.empty((len(rows), len(ports), len(ports)), dtype=complex)
        for i, dst in enumerate(indices):
            for j, src in enumerate(indices):
                label = f"S[{dst}][{src}]"
                magnitude = headers.index(f"|{label}| (dB)")
                phase = headers.index(f"arg({label}) (deg.)")
                s[:, i, j] = [
                    (
                        0
                        if row[magnitude] == -math.inf
                        else cmath.rect(10 ** (row[magnitude] / 20), math.radians(row[phase]))
                    )
                    for row in rows
                ]
        refs = np.empty((len(rows), len(ports)), dtype=complex)
        refs[:, : len(measured)] = [p.resistance_ohm for _, p in measured]
        if waves:
            z_headers, z_rows = _read_table(root / "port-Z.csv")
            if [row[0] for row in z_rows] != [row[0] for row in rows]:
                raise ValueError("Palace wave-port impedance frequencies do not align")
            for column, (index, _) in enumerate(waves, len(measured)):
                real = z_headers.index(f"Re{{Z_PV[{index}]}} (Ohm)")
                imag = z_headers.index(f"Im{{Z_PV[{index}]}} (Ohm)")
                refs[:, column] = [complex(row[real], row[imag]) for row in z_rows]
        outputs = _network(study, [row[0] * 1e9 for row in rows], s, ports, references=refs)
        for column in range(len(measured), len(ports)):
            for point, z in enumerate(refs[:, column], 1):
                outputs[f"point.{point}.reference.{column + 1}.real"] = Quantity(
                    float(z.real), "ohm"
                )
                outputs[f"point.{point}.reference.{column + 1}.imag"] = Quantity(
                    float(z.imag), "ohm"
                )
    return outputs, {"tables": tables, "groups": groups, **labels}


class PalaceBackend:
    """Use a local Palace binary or an explicit launcher prefix, including WSL or MPI."""

    name = "palace"
    operations = frozenset({"electromagnetics.solve"})
    studies = frozenset(_TYPES)

    def __init__(self, output_directory, *, command=("palace",), timeout=1800):
        self.directory = Path(output_directory).resolve()
        if isinstance(command, (str, Path)):
            command = (command,)
        self.command = tuple(map(str, command))
        if not self.command or not self.command[0] or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Palace needs a command and positive timeout")
        self.timeout = timeout

    def prepare(self, request: CalculationRequest) -> Path:
        """Write a standalone Gmsh mesh, Palace input and layout provenance."""
        return self._prepare(request)[0]

    def _prepare(self, request: CalculationRequest) -> tuple[Path, Any, dict]:
        scene = _scene(request)
        if scene.study.kind not in self.studies:
            raise BackendUnavailable(f"Palace does not implement {scene.study.kind!r}")
        self.directory.mkdir(parents=True, exist_ok=True)
        directory = Path(mkdtemp(prefix=f"{request.identity[:12]}-", dir=self.directory))
        groups = _mesh(scene, directory / "geometry.msh")
        groups["grounds"] = list(scene.grounds)
        config = _config(scene, groups)
        (directory / "palace.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        (directory / "manifest.json").write_text(
            json.dumps(
                {
                    "request_id": request.identity,
                    "revision": request.context.revision,
                    "backend": self.name,
                    "groups": groups,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return directory, scene, groups

    def evaluate(self, request):
        """Run Palace and return SI quantities with the native result paths."""
        directory, scene, groups = self._prepare(request)
        try:
            with (directory / "palace.log").open("wb") as log:
                subprocess.run(
                    [*self.command, "palace.json"],
                    cwd=directory,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=True,
                )
        except FileNotFoundError as exc:
            raise BackendUnavailable(f"Palace command unavailable: {self.command[0]!r}") from exc
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            log_path = directory / "palace.log"
            text = log_path.read_text(encoding="utf-8", errors="replace")
            if "additional property 'Superconductor'" in text:
                raise BackendUnavailable(
                    f"This Palace binary lacks magnetostatic kinetic sheet support "
                    f"(Superconductor boundary). Use Palace v0.20 or later. See {log_path}"
                ) from exc
            raise RuntimeError(f"Palace execution failed. See {directory / 'palace.log'}") from exc
        log_path = directory / "palace.log"
        with log_path.open(encoding="utf-8", errors="replace") as log:
            if any("linear solver did not converge" in line.casefold() for line in log):
                raise RuntimeError(f"Palace linear solver failed to converge. See {log_path}")
        outputs, evidence = _results(directory, scene.study, groups)
        fields = [p.relative_to(directory).as_posix() for p in sorted(directory.rglob("*.pvd"))]
        evidence.update(directory=str(directory), fields=fields, study=scene.study.kind)
        if scene.study.flux_surfaces:
            evidence["flux_reference_current_A"] = 1.0
        error_report = directory / "results" / "error-indicators.csv"
        if error_report.is_file():
            headers, rows = _read_table(error_report)
            norm = rows[-1][headers.index("Norm")]
            evidence["error_estimator"] = norm
            if scene.study.adaptive_passes:
                evidence["converged"] = norm <= scene.study.tolerance
        return CalculationResult(request.identity, request.context, outputs, self.name, evidence)
