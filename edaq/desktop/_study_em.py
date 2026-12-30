"""Extract a selected component's local base-metal masks for electrostatics."""

import json
import os
import shutil
from dataclasses import asdict
from importlib.util import find_spec

import numpy as np
from shapely import from_wkb, union_all
from shapely.affinity import translate

from edaq.electromagnetics import AnsysBackend, COMSOLBackend, EMService, EMStudy, PalaceBackend
from edaq.electromagnetics._scene import _scene
from edaq.interfaces.analysis import (
    AnalysisContext,
    BackendUnavailable,
    CalculationRequest,
    content_revision,
    layout_snapshot,
)

from ._i18n import tr


def local_request(design, target, settings):
    name, chip = target["name"], target["chip"]
    snapshot = layout_snapshot(design)
    if content_revision(snapshot) != target["layout"]:
        raise ValueError(tr("实际重建与所选版图版本不符，请先按 F5 重新生成"))
    items = [
        r
        for r in snapshot["geometry"]
        if r["component"] == name and r["chip"] == chip and r["layer"] == "base_metal"
    ]
    if not items or not any(row["subtract"] for row in items):
        raise ValueError(tr("局部静电分析需要带地平面挖空的基础金属器件"))
    shapes = [from_wkb(bytes.fromhex(row["wkb"])) for row in items]
    x0, y0, x1, y1 = union_all(shapes).bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    margin = settings["margin_um"] * 1e-6
    if not 0 < margin <= 0.01:
        raise ValueError(tr("局部边界距离无效"))
    size = (x1 - x0 + 2 * margin, y1 - y0 + 2 * margin)
    backend = settings["backend"]
    study = EMStudy(
        "capacitance",
        chip=chip,
        max_element_m=settings["mesh_um"] * 1e-6,
        substrate_permittivity=settings["permittivity"],
        padding_m=margin,
        tolerance=0.01 if backend == "ansys" else 1e-6,
        adaptive_passes=12 if backend == "ansys" else 0,
    )
    model = {
        "source": target,
        "center_m": [cx, cy],
        "coordinate_unit": "m",
        "chips": {chip: {**snapshot["chips"][chip], "size": size}},
        "technology": {
            "name": snapshot["technology"]["name"],
            "layers": sorted(snapshot["technology"]["layers"]),
        },
        "geometry": [
            {**r, "wkb": translate(s, -cx, -cy).wkb_hex} for r, s in zip(items, shapes, strict=True)
        ],
        "em_study": asdict(study),
    }
    context = AnalysisContext(name, content_revision(model), model["technology"]["name"])
    return CalculationRequest(
        "electromagnetics.solve", context, options={"requested_backend": backend}, model=model
    )


def _solver(backend, folder, native):
    if backend == "ansys":
        version = os.getenv("EDAQ_AGENT_ANSYS_VERSION")
        if (
            not version
            and os.getenv("ANSYSEM_ROOT221")
            and not any(k.startswith("ANSYSEM_ROOT") and k != "ANSYSEM_ROOT221" for k in os.environ)
        ):
            version = "2022.1"
        return AnsysBackend(folder, version=version, non_graphical=version != "2022.1")
    if backend == "comsol":
        return COMSOLBackend(folder, version=os.getenv("EDAQ_COMSOL_VERSION"))
    if backend != "palace":
        raise ValueError(tr("请选择 Ansys、COMSOL 或 Palace"))
    command = json.loads(os.getenv("EDAQ_AGENT_PALACE_COMMAND_JSON", '["palace"]'))
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(s, str) and s for s in command)
    ):
        raise ValueError(tr("EDAQ_AGENT_PALACE_COMMAND_JSON 应为非空命令列表"))
    if native and not shutil.which(command[0]):
        raise BackendUnavailable(
            tr("未找到 Palace 可执行程序，请配置 EDAQ_AGENT_PALACE_COMMAND_JSON 或 PATH")
        )
    return PalaceBackend(folder, command=command)


def differential_ff(outputs):
    """Charge +q and -q on two floating islands, solve V1 - V2 from Maxwell C."""
    matrix = np.array([[outputs[f"C.{i}.{j}"].to("fF").value for j in (1, 2)] for i in (1, 2)])
    if (
        not np.allclose(matrix, matrix.T, rtol=0.01, atol=1e-6)
        or matrix[0, 1] > 0
        or matrix[1, 0] > 0
    ):
        raise ValueError(tr("电容矩阵互易性或互容符号无效"))
    matrix = (matrix + matrix.T) / 2
    if np.linalg.eigvalsh(matrix).min() <= 0 or np.any(matrix.sum(axis=1) < 0):
        raise ValueError(tr("电容矩阵需正定，且对地电容非负"))
    charge = np.array([1.0, -1.0])
    return float(1 / (charge @ np.linalg.solve(matrix, charge)))


def evaluate_em(design, request, folder, workspace):
    settings, action = request["em"], request["kind"]
    backend = settings["backend"]
    req = local_request(design, request["subject"], settings)
    scene = _scene(req)
    signals = sorted(set(scene.conductors) - set(scene.grounds))
    if not signals:
        raise ValueError(tr("所选基础金属与地连通，没有可提取的浮置电极"))
    (folder / "em-request.json").write_text(
        json.dumps(asdict(req), indent=2, allow_nan=False), encoding="utf8"
    )
    result = {
        "request_id": req.identity,
        "backend": backend,
        "conductors": signals,
        "grounds": scene.grounds,
        "size_um": [v * 1e6 for v in req.model["chips"][scene.study.chip]["size"]],
        "adapter_installed": find_spec(
            {"ansys": "pyaedt", "comsol": "mph", "palace": "gmsh"}[backend]
        )
        is not None,
        "status": "prepared",
    }
    solver = _solver(backend, folder, action == "solve")
    if action == "mesh":
        if backend != "palace":
            raise ValueError(tr("独立网格导出仅支持 Palace"))
        result.update(status="meshed", mesh=str(solver.prepare(req)))
    elif action == "solve":
        # Do not orphan running native applications on cancellation.
        (workspace / "running-solver").touch()
        if (workspace / "cancel").exists():
            raise InterruptedError(tr("已取消"))
        solved = EMService([solver]).evaluate(req)
        required = {f"C.{i+1}.{j+1}" for i in range(len(signals)) for j in range(len(signals))}
        if not required.issubset(solved.outputs):
            raise RuntimeError(tr("求解器没有返回完整电容矩阵"))
        result["matrix_ff"] = {key: solved.outputs[key].to("fF").value for key in sorted(required)}
        if len(signals) == 2 and request["subject"]["role"] == "qubit":
            result["differential_ff"] = differential_ff(solved.outputs)
        result.update(status="solved", result=asdict(solved))
    return {"em": result}
