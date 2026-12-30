"""Native Ansys HFSS and Q3D studies through PyAEDT."""

import csv
import math
import re
from contextlib import suppress
from importlib import import_module
from pathlib import Path
from tempfile import mkdtemp
from threading import RLock

from shapely.geometry import LineString, Point

from edaq.interfaces.analysis import BackendUnavailable, CalculationResult, Quantity

from ._ansys_epr import _mode_epr
from ._ansys_geometry import _geometry, _mm, _required
from ._ansys_ports import _assign_ports, _driven_results
from ._scene import _scene

_LOCK = RLock()


def _hfss_setup(app, scene):
    study = scene.study
    ports = _assign_ports(app, scene)
    settings = {"MaximumPasses": study.adaptive_passes or 6, "BasisOrder": study.order - 1}
    if study.kind == "eigenmode":
        settings.update(
            MinimumFrequency=f"{study.target_hz}Hz",
            NumModes=study.modes,
            ConvergeOnRealFreq=True,
            MaxDeltaFreq=study.tolerance * 100,
        )
    else:
        settings.update(Frequency=f"{study.target_hz}Hz", MaxDeltaS=study.tolerance)
    setup = _required(app.create_setup("EDAQ", **settings), "create HFSS setup")
    if study.kind == "driven":
        _required(
            setup.create_single_point_sweep(
                "GHz",
                [value / 1e9 for value in study.frequencies_hz],
                name="Frequencies",
                save_single_field=bool(study.save_fields),
                save_fields=bool(study.save_fields),
            ),
            "create HFSS sweep",
        )
    return ports


def _mode_frequency(app, mode, part="re"):
    expression = f"{part}(Mode({mode}))"
    report = _required(
        app.post.get_solution_data(
            expressions=expression,
            setup_sweep_name="EDAQ : LastAdaptive",
            report_category="Eigenmode Parameters",
        ),
        f"retrieve HFSS mode {mode}",
    )
    value = report.data_real(expression, convert_to_SI=True)
    if not len(value) or not math.isfinite(value[0]) or (part == "re" and value[0] <= 0):
        raise RuntimeError(f"Invalid HFSS mode frequency for mode {mode}")
    return float(value[0])


def _solve(app, cores):
    if not app.analyze_setup("EDAQ", cores=cores):
        messages = app.odesktop.GetMessages(app.project_name, app.design_name, 2)
        raise RuntimeError(
            f"AEDT could not solve EDAQ setup in {app.project_file}: {list(messages)[-5:]}"
        )


def _kinetic_mode(app, scene, cores):
    # HFSS eigenanalysis only accepts frequency-independent impedance. Iterate
    # the actual modal frequency in Xs=2*pi*f*Ls until it matches the solve.
    frequency = scene.study.target_hz
    history = []
    sheet_inductances = {
        f"film_{name}": film["kinetic_inductance_h_sq"]
        for name, film in scene.conductor_material.items()
        if film["kinetic_inductance_h_sq"]
    }
    films = {b.name: b for b in app.boundaries if b.name in sheet_inductances}
    if films.keys() != sheet_inductances.keys():
        raise RuntimeError("HFSS omitted a kinetic sheet boundary from the eigenmode iteration")
    for _ in range(16):
        _solve(app, cores)
        solved = _mode_frequency(app, 1)
        history.append((frequency, solved))
        if abs(solved - frequency) <= min(scene.study.tolerance, 1e-3) * solved:
            return history
        frequency = solved
        for name, boundary in films.items():
            boundary.props["Reactance"] = str(math.tau * frequency * sheet_inductances[name])
            _required(boundary.update(), f"update kinetic reactance {boundary.name}")
    raise RuntimeError(f"HFSS kinetic-sheet frequency iteration did not converge: {history}")


def _hfss_results(app, scene, directory, ports):
    study = scene.study
    if study.kind == "eigenmode":
        outputs = {}
        for i in range(1, study.modes + 1):
            frequency = _mode_frequency(app, i)
            damping = abs(_mode_frequency(app, i, "im"))
            outputs[f"mode.{i}.frequency"] = Quantity(frequency, "Hz")
            if damping > 0:
                outputs[f"mode.{i}.quality_factor"] = Quantity(
                    frequency / (2 * damping), "dimensionless"
                )
        evidence = _mode_epr(app, scene, outputs)
        return outputs, evidence
    return _driven_results(app, study, directory, ports)


def _rl_face(obj, xy):
    point = Point(_mm(xy))
    matches = []
    for face in obj.faces:
        positions = [vertex.position for vertex in face.vertices]
        if not positions or max(p[2] for p in positions) - min(p[2] for p in positions) < 1e-8:
            continue
        projected = sorted({tuple(p[:2]) for p in positions})
        if len(projected) == 2 and LineString(projected).distance(point) <= 1e-6:
            matches.append(face.id)
    if len(matches) != 1:
        raise ValueError(f"Q3D terminal at {xy!r} must identify exactly one side face")
    return matches[0]


def _q3d_setup(app, scene, nets):
    if len(scene.grounds) == len(scene.conductors):
        raise ValueError("Q3D needs at least one ungrounded conductor")
    for name, objects in nets.items():
        kind = "Ground" if name in scene.grounds else "Signal"
        _required(app.assign_net(objects, net_name=name, net_type=kind), f"assign {name} net")
    study = scene.study
    setup = _required(
        app.create_setup(
            "EDAQ", AdaptiveFreq=f"{study.target_hz}Hz", SaveFields=bool(study.save_fields)
        ),
        "create Q3D setup",
    )
    settings: tuple[str, ...]
    if study.kind == "rl":
        setup.props.pop("Cap", None)
        used = set()
        for i, path in enumerate(study.rl_paths, 1):
            matches = []
            for xy in (path.source_m, path.sink_m):
                sheets = [
                    sheet
                    for sheet, shape in scene.conductors.items()
                    if sheet not in scene.grounds and shape.boundary.distance(Point(xy)) <= 1e-9
                ]
                if len(sheets) != 1:
                    raise ValueError(f"RL path {path.name!r} terminal must select one signal face")
                matches.append(sheets[0])
            name = scene.conductor_nets[matches[0]]
            if scene.conductor_nets[matches[1]] != name or name in used:
                raise ValueError(f"RL path {path.name!r} needs its own continuous signal net")
            used.add(name)
            src, dst = (
                _rl_face(app.modeler[sheet], xy)
                for sheet, xy in zip(matches, (path.source_m, path.sink_m), strict=True)
            )
            if src == dst:
                raise ValueError(f"RL path {path.name!r} needs distinct source and sink faces")
            _required(app.source(src, name=f"SRC{i}", net_name=name), f"assign source {path.name}")
            _required(app.sink(dst, name=f"SNK{i}", net_name=name), f"assign sink {path.name}")
        settings = ("DC", "AC")
    else:
        setup.props.pop("AC", None)
        setup.props.pop("DC", None)
        settings = ("Cap",)
        setup.props["Cap"]["Solver Type"] = "Direct"
    for key in settings:
        setup.props[key]["MaxPass"] = study.adaptive_passes or 10
        setup.props[key]["PerError"] = study.tolerance * 100
    _required(setup.update(), "configure Q3D setup")


def _q3d_results(app, scene, directory):
    if scene.study.kind == "rl":
        return _q3d_rl_results(app, scene.study, directory)
    path = directory / "capacitance.csv"
    _required(
        app.export_matrix_data(
            str(path), problem_type="C", setup="EDAQ", c_unit="fF", matrix_type="Maxwell"
        ),
        "export Q3D Maxwell capacitance matrix",
    )
    return _read_capacitance_matrix(scene, path)


def _q3d_rl_results(app, study, directory):
    outputs = {}
    labels = {}
    for mode in ("dc", "ac"):
        path = directory / f"{mode}-rl.csv"
        _required(
            app.export_matrix_data(
                str(path),
                problem_type=f"{mode.upper()} RL",
                setup="EDAQ",
                r_unit="ohm",
                l_unit="nH",
                matrix_type="Maxwell",
                freq=f"{study.target_hz / 1e9:.15g}",
                freq_unit="GHz",
            ),
            f"export Q3D {mode.upper()} RL matrices",
        )
        labels[mode] = path.name
        outputs.update(_read_rl_matrices(path, mode, len(study.rl_paths)))
    outputs["ac.frequency"] = Quantity(study.target_hz, "Hz")
    return outputs, {"rl_paths": [p.name for p in study.rl_paths], "matrices": labels}


def _read_rl_matrices(path, mode, size):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = [[cell.strip() for cell in row] for row in csv.reader(file)]
    if ["R Units:ohm", "L Units:nH"] not in rows:
        raise RuntimeError(f"Unexpected Q3D RL units: {path}")
    outputs = {}
    for kind, quantity, scale, unit in (
        ("Resistance", "R", 1.0, "ohm"),
        ("Inductance", "L", 1e-9, "H"),
    ):
        try:
            start = (
                next(
                    i
                    for i, row in enumerate(rows)
                    if len(row) == 1 and f"{kind} Matrix".casefold() in row[0].casefold()
                )
                + 1
            )
            columns = rows[start]
            indices = [
                next(j for j, label in enumerate(columns) if label.split(":")[-1] == f"SRC{i}")
                for i in range(1, size + 1)
            ]
            table = {row[0]: row for row in rows[start + 1 : start + size + 1]}
            for i, destination in enumerate(indices, 1):
                for j, source in enumerate(indices, 1):
                    value = float(table[columns[destination]][source]) * scale
                    if not math.isfinite(value):
                        raise ValueError("Q3D returned a nonfinite RL coefficient")
                    outputs[f"{mode}.{quantity}.{i}.{j}"] = Quantity(value, unit)
        except (StopIteration, IndexError, KeyError, ValueError) as exc:
            raise RuntimeError(f"Invalid Q3D {kind.lower()} matrix: {path}") from exc
    return outputs


def _read_capacitance_matrix(scene, path):
    canonical = getattr(scene, "conductor_nets", {})
    names = list(
        dict.fromkeys(
            canonical.get(sheet, sheet) for sheet in scene.conductors if sheet not in scene.grounds
        )
    )
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = [[cell.strip() for cell in row] for row in csv.reader(file)]
    try:
        if not any(row and row[0].replace(" ", "") == "CUnits:fF" for row in rows):
            raise ValueError("Expected femtofarads in the Q3D export")
        start = rows.index(["Capacitance Matrix"]) + 1
        columns = rows[start]
        by_name = {}
        for row in rows[start + 1 :]:
            if not row or not row[0]:
                break
            by_name[row[0]] = row
        if any(
            not math.isfinite(float(by_name[a][columns.index(b)]))
            or a == b
            and float(by_name[a][columns.index(b)]) <= 0
            for a in names
            for b in names
        ):
            raise ValueError("Q3D returned an invalid Maxwell capacitance coefficient")
        outputs = {
            f"C.{i}.{j}": Quantity(float(by_name[dest][columns.index(src)]) * 1e-15, "F")
            for i, dest in enumerate(names, 1)
            for j, src in enumerate(names, 1)
        }
    except (StopIteration, IndexError, ValueError, KeyError) as exc:
        raise RuntimeError(f"Invalid Q3D Maxwell capacitance matrix: {path}") from exc
    return outputs, {"conductors": names, "matrix": path.name}


def _convergence(directory):
    reports = {}
    for path in sorted(directory.glob("convergence*.prop")):
        content = path.read_text(encoding="utf-8-sig", errors="replace")
        thresholds: dict[str, float | bool] = {
            key.casefold(): float(value)
            for key, value in re.findall(
                r"(?mi)^\s*(Target|Current)\s*:\s*([\d.eE+-]+)\s*$", content
            )
        }
        if thresholds.keys() == {"target", "current"}:
            thresholds["converged"] = float(thresholds["current"]) <= float(thresholds["target"])
        native_flag = re.search(r"(?mi)^\s*Converged\s*:\s*(Yes|No)\s*$", content)
        if native_flag:
            thresholds["converged"] = native_flag[1].casefold() == "yes"
        reports[path.name] = thresholds
    return reports


class AnsysBackend:
    """Run HFSS or Q3D in a dedicated Electronics Desktop project."""

    name = "ansys"
    operations = frozenset({"electromagnetics.solve"})
    studies = frozenset({"capacitance", "driven", "eigenmode", "rl"})

    def __init__(self, output_directory, *, version=None, cores=2, non_graphical=True):
        self.directory = Path(output_directory).resolve()
        self.version = version
        self.cores = cores
        self.non_graphical = non_graphical
        if type(cores) is not int or cores < 1:
            raise ValueError("Ansys requires a positive core count")

    def evaluate(self, request):
        """Model, solve and retain the native AEDT project and reports."""
        scene = _scene(request)
        study = scene.study
        if (
            study.kind not in self.studies
            or study.backend_options
            or study.min_element_m is not None
            or study.mesh_boxes
        ):
            raise ValueError("Unsupported Ansys study, mesh settings or native options")
        kinetic_mode = study.kind == "eigenmode" and any(
            m["kinetic_inductance_h_sq"] for m in scene.conductor_material.values()
        )
        if kinetic_mode and study.modes != 1:
            raise BackendUnavailable(
                "Use one isolated eigenmode for a self-consistent HFSS kinetic-sheet solve"
            )
        if study.kind == "rl" and any(
            material.get("perfect_conductor") or material["kinetic_inductance_h_sq"]
            for material in scene.conductor_material.values()
        ):
            raise BackendUnavailable(
                "Q3D RL requires normal conductors with finite bulk conductivity"
            )
        if study.order > 3 or study.kind == "eigenmode" and study.boundary == "absorbing":
            raise ValueError("Ansys requires order 1–3 and a PEC enclosure for eigenmodes")
        try:
            aedt = import_module("ansys.aedt.core")
        except ImportError as exc:
            raise BackendUnavailable("Install edaq[ansys] and Ansys Electronics Desktop") from exc
        self.directory.mkdir(parents=True, exist_ok=True)
        directory = Path(mkdtemp(prefix=f"{request.identity[:12]}-", dir=self.directory))
        project = directory / f"edaq_{directory.name.replace('-', '_')}.aedt"
        hfss = study.kind in {"driven", "eigenmode"}
        settings = dict(
            project=str(project),
            version=self.version,
            non_graphical=self.non_graphical,
            new_desktop=True,
            close_on_exit=True,
        )
        with _LOCK:
            desktop = None
            app = None
            native = None
            try:
                kind = "Eigenmode" if study.kind == "eigenmode" else "Modal"
                if self.version == "2022.1":
                    # COM opens a graphical desktop on this release. Name the project before
                    # attaching PyAEDT, whose default HFSS solution names changed after 2022 R1.
                    if self.non_graphical:
                        raise ValueError("AEDT 2022.1 requires non_graphical=False")
                    win32 = import_module("win32com.client")
                    desktop = win32.Dispatch("Ansoft.ElectronicsDesktop.2022.1").GetAppDesktop()
                    native = desktop.NewProject()
                    design_type = "HFSS" if hfss else "Q3D Extractor"
                    native_kind = ("DrivenModal" if kind == "Modal" else kind) if hfss else "Matrix"
                    native.InsertDesign(design_type, "EDAQ", native_kind, "")
                    native.SaveAs(str(project), True)
                    settings.update(
                        project=str(project),
                        design="EDAQ",
                        new_desktop=False,
                        close_on_exit=False,
                    )
                if hfss:
                    app = (
                        aedt.Hfss(**settings)
                        if native is not None
                        else aedt.Hfss(solution_type=kind, **settings)
                    )
                else:
                    app = aedt.Q3d(**settings)
            except Exception as exc:
                if native is not None and desktop is not None:
                    with suppress(Exception):
                        desktop.CloseProject(native.GetName())
                raise BackendUnavailable(f"Could not start Electronics Desktop: {exc}") from exc
            try:
                if Path(app.project_file).resolve() != project:
                    raise RuntimeError("AEDT opened a different project")
                nets = _geometry(app, scene, hfss)
                if hfss:
                    ports = _hfss_setup(app, scene)
                else:
                    _q3d_setup(app, scene, nets)
                _required(app.save_project(), "save project")
                iterations = None
                if kinetic_mode:
                    iterations = _kinetic_mode(app, scene, self.cores)
                else:
                    _solve(app, self.cores)
                _required(app.save_project(), "save solved project")
                if hfss:
                    outputs, evidence = _hfss_results(app, scene, directory, ports)
                else:
                    outputs, evidence = _q3d_results(app, scene, directory)
                if iterations:
                    evidence["sheet_frequency_iteration_hz"] = iterations
                convergence = directory / "convergence.prop"
                app.export_convergence("EDAQ", output_file=str(convergence))
                version = str(app.odesktop.GetVersion())
            finally:
                if native is None:
                    app.release_desktop(close_projects=True, close_desktop=True)
                elif desktop is not None:
                    with suppress(Exception):
                        desktop.CloseProject(project.stem)
                    app.release_desktop(close_projects=False, close_desktop=False)
        evidence.update(
            directory=str(directory), project=project.name, version=version, study=study.kind
        )
        if not hfss:
            evidence["conductor_model"] = (
                "equipotential finite-thickness nets"
                if study.kind == "capacitance"
                else "finite bulk conductivity, normal-state AC/DC RL"
            )
            evidence["outer_boundary"] = (
                "grounded metal enclosure"
                if study.kind == "capacitance" and study.boundary == "pec"
                else "unbounded Q3D exterior"
            )
        evidence["convergence"] = _convergence(directory)
        native_results = project.with_suffix(".aedtresults")
        if native_results.is_dir():
            evidence["results_directory"] = native_results.name
        return CalculationResult(request.identity, request.context, outputs, self.name, evidence)
