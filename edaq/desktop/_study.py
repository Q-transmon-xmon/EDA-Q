"""Revision-bound local transmon screening and reviewable QSteer proposals."""

import json
import math
from dataclasses import asdict

from edaq.equivalent_circuit import (
    CircuitBackend,
    CircuitElement,
    CircuitModel,
    LossChannel,
    calculate_coherence,
)
from edaq.interfaces.analysis import AnalysisContext, CalculationRequest, Quantity, content_revision
from edaq.optimization import (
    Goal,
    OptimizationProblem,
    QSteerStrategy,
    Stage,
    Variable,
    coordinate_search,
    run_optimization,
)

from ._i18n import tr

LOCAL_RATIONALE = "本地解析建议，按 f ∝ C⁻¹ᐟ² 估计下一步，再用能谱求解器复算。"


def subject(document, data, name):
    item = data["items"][name]
    return {
        "name": name,
        "role": item["role"],
        "chip": item["chip"],
        "dimensions_um": item["attrs"],
        "project": content_revision(document.project.document),
        "profile": document.profile,
        "layout": data["layout_revision"],
        "pdk": data["pdk_revision"],
    }


def width_window(target):
    width = target["dimensions_um"]["island_width"]
    return Variable(width, round(0.75 * width, 3), round(1.25 * width, 3), "um", 0.001)


def _capacitance(target, settings, width):
    # Linear *local* sensitivity around a supplied calibration point.
    c, fixed = settings["cap_ff"], settings["fixed_ff"]
    if not 0 <= fixed < c:
        raise ValueError(tr("固定电容应小于基准总电容"))
    return fixed + (c - fixed) * width / width_window(target).initial


def _circuit(target, settings, width):
    cap = _capacitance(target, settings, width)
    model = CircuitModel(
        target["name"],
        ("differential",),
        (
            CircuitElement("C", 1, 0, Quantity(cap, "fF")),
            CircuitElement("J", 1, 0, Quantity(settings["ej_ghz"], "GHz")),
        ),
        offset_charge=settings["charge"],
        source=content_revision([target, settings, width]),
    )
    payload = {"circuit": asdict(model)}
    return CalculationRequest(
        "equivalent_circuit.solve",
        AnalysisContext(model.name, content_revision(payload), target["pdk"]),
        model=payload,
    )


def _verify(target, settings, cap):
    try:
        from edaq.agent.tools import call_tool
    except ImportError as exc:
        raise ImportError(tr("Harness 复核需要安装 edaq[agent]")) from exc

    inputs = {
        "context": content_revision([target["pdk"], "desktop-transmon-v1"]),
        "tool": "edaq_circuit_solve",
        "arguments": {
            "name": "transmon",
            "node_names": ["differential"],
            "offset_charge": settings["charge"],
            "elements": [
                {"kind": "C", "u": 1, "v": 0, "value": {"value": cap, "unit": "fF"}},
                {
                    "kind": "J",
                    "u": 1,
                    "v": 0,
                    "value": {"value": settings["ej_ghz"], "unit": "GHz"},
                },
            ],
        },
        "targets": {
            "f01": {
                "value": settings["goal"],
                "unit": "GHz",
                "tolerance": settings["tol_mhz"] / 1000,
            }
        },
    }
    for operation in ("edaq_harness_plan", "edaq_harness_run"):
        result = call_tool(operation, inputs)
        if not result.get("result"):
            raise ValueError(result["error"]["message"])
    return result["result"]


def proposal_context(target, settings):
    var = width_window(target)
    return {
        "schema": "edaq.desktop.width.v1",
        "subject": target,
        "calibration": settings,
        "variable": {"width": asdict(var)},
        "model": "C_fF = fixed_ff + (cap_ff - fixed_ff) * width / initial. Effective single-mode transmon.",
        "goal": "Minimize abs(f01_GHz - goal). tol_mhz in MHz. Return absolute widths in um and rationale; keep context_id.",
    }


def proposal_template(target, settings):
    context = proposal_context(target, settings)
    return {
        "context_id": content_revision(context),
        "context": context,
        "proposals": [{"design_variables": {"width": {"proposed": None}}, "rationale": ""}],
    }


def _strategy(target, settings, request):
    method = request["strategy"]
    if method == "coordinate":
        return coordinate_search
    if method == "agent":
        packet = request["packet"]
        if not isinstance(packet, dict) or packet.get("context_id") != content_revision(
            proposal_context(target, settings)
        ):
            raise ValueError(tr("智能体提案对应的工程、器件或分析设置已变化，请重新导出任务"))
        entries = packet.get("proposals")
        if not isinstance(entries, list) or not 1 <= len(entries) <= 50:
            raise ValueError(tr("请提供 1 至 50 条 QSteer 提案"))
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("design_variables"), dict):
                raise ValueError(tr("提案缺少 design_variables"))
            variables = entry["design_variables"]
            value = variables.get("width")
            if isinstance(value, dict):
                value = value.get("proposed")
            if (
                set(variables) != {"width"}
                or type(value) not in (float, int)
                or not math.isfinite(value)
            ):
                raise ValueError(tr("只允许提议有限数值的 width，单位为 µm"))
        proposals = iter(entries)
        return QSteerStrategy(
            lambda prompt, model: next(proposals), model="agent-file", max_step=0.12
        )
    if method == "chat":
        from importlib import import_module

        try:
            chat = import_module("experiments.qdo_comparison.common.llm_client").chat
        except (ImportError, AttributeError) as exc:
            raise ValueError(tr("请配置原 QSteer 客户端或选择本地建议、智能体文件")) from exc

        return QSteerStrategy(chat, model=request["model"], max_step=0.12)
    if method != "local":
        raise ValueError(tr("未知候选策略"))

    def propose(prompt, *, model):
        # Deterministic proposer for use without a chat endpoint. Use QSteer's
        # current best point, measured f01 and bounds, never an external model.
        state = json.loads(prompt.split("\n", 1)[1])
        var = state["design_variables"]["width"]
        current = var["value"]
        observed = next(
            (
                r["metrics"]["spectrum.f01"]["value"]
                for r in reversed(state["history"])
                if r["parameters"]["width"] == current and r["status"] == "evaluated"
            ),
            None,
        )
        if observed is None:
            raise StopIteration
        fixed = settings["fixed_ff"]
        cap = _capacitance(target, settings, current)
        estimate = current * (cap * (observed / settings["goal"]) ** 2 - fixed) / (cap - fixed)
        width = min(var["max"], max(var["min"], estimate))
        if abs(width - current) < var["grid"] / 2:
            raise StopIteration
        return {
            "design_variables": {"width": {"proposed": width}},
            "rationale": LOCAL_RATIONALE,
        }

    return QSteerStrategy(propose, model="local-capacitance-law", max_step=0.12)


def screen(request, folder):
    target, settings = request["subject"], request["settings"]
    variable = width_window(target)
    if settings["goal"] <= 0 or settings["tol_mhz"] <= 0:
        raise ValueError(tr("目标频率和容差必须为正"))
    backend = CircuitBackend()

    def prepare(values, _parents):
        return _circuit(target, settings, values["width"])

    problem = OptimizationProblem(
        "desktop_transmon",
        {"width": variable},
        {
            "spectrum.f01": Goal(
                Quantity(settings["goal"], "GHz"), Quantity(settings["tol_mhz"], "MHz")
            )
        },
        (Stage("spectrum", ("width",), (), prepare, backend.evaluate),),
        version=content_revision(proposal_context(target, settings)),
    )
    optimize = request["kind"] == "tune"
    trials = request["trials"] if optimize else 1
    if not 1 <= trials <= 51:
        raise ValueError(tr("候选数量超出范围"))
    run = run_optimization(
        problem,
        _strategy(target, settings, request) if optimize else coordinate_search,
        max_trials=trials,
        directory=folder / "optimization",
    )
    for trial in run["history"]:
        width = trial["parameters"]["width"]
        trial["cap_ff"] = _capacitance(target, settings, width)
    best = run["best"]
    result = backend.evaluate(_circuit(target, settings, best["parameters"]["width"]))
    loss = calculate_coherence(
        result,
        (
            LossChannel(
                "effective", "quality_factor", Quantity(settings["quality"], "dimensionless")
            ),
            LossChannel("phase", "dephasing", Quantity(settings["dephase"], "1/s")),
        ),
    )
    payload = {"run": run, "spectrum": asdict(result), "coherence": asdict(loss)}
    if "comparison" in request:
        previous = request["comparison"]
        freq = result.outputs["f01"].to("GHz").value
        payload["comparison"] = {
            **previous,
            "current_ghz": freq,
            "shift_mhz": 1000 * (freq - previous["prediction_ghz"]),
        }
    if request["kind"] == "verify":
        payload["verifier"] = _verify(target, settings, best["cap_ff"])
    return payload
