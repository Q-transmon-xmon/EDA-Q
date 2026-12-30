"""Prepare fabrication review inputs from the two-die masks and the PDK reference."""

import csv
import io
import zipfile
from collections import Counter
from pathlib import Path

import klayout.db as kdb


def _junction_inventory(work, pdk, devices, profile):
    """Associate a coupon only after comparing the actual deposited layer to its template."""
    from scpdk.physical import geometry, layers, read

    refs = {"qubit": ("transmon", "Q14"), "coupler": ("coupler", "C14-15")}
    source = {}
    for role, (template, _) in refs.items():
        cell = read(pdk / "cells" / (template + ".oas"))
        source[role] = geometry(cell, layers(cell)[2, 0])
    mask = read(work / "masks/qubit.gds")
    if mask.dbu != 0.001:
        raise ValueError("Junction comparison requires the 1 nm source grid")
    drawn = geometry(mask, layers(mask)[2, 0])
    with zipfile.ZipFile(pdk / "reference/tunable36.zip") as archive:
        data = archive.read("layout-data/junction-targets.csv").decode("utf-8-sig")
    targets = {row["device"]: row for row in csv.DictReader(io.StringIO(data))}
    result = []
    expected = kdb.Region()
    ra = profile["resistance_area_product_ohm_um2"]
    low, high = profile["resistance_area_product_window_ohm_um2"]
    for device in devices:
        role = device["role"]
        if device["kind"] != "tunable" or device["junction_count"] != 2:
            raise ValueError(f"{device['id']}: expected a two-branch oscillator")
        shift = kdb.Trans(*(round(device[key] / mask.dbu) for key in ("x_um", "y_um")))
        expected.insert(source[role].transformed(shift))
        template_id = refs[role][1]
        request = targets[template_id]
        if "SQUID_Rn_model_kohm" in request:
            loop_rn = float(request["SQUID_Rn_model_kohm"]) * 1000
            rn = 2 * loop_rn  # Equal branches in the reference SQUID model.
        else:
            rn = float(request["branch_Rn_model_kohm"]) * 1000
            loop_rn = rn / 2
        area = ra / rn
        result.append(
            {
                "device": device["id"],
                "role": role,
                "branches": 2,
                "structure": "SQUID",
                "template_reference": template_id,
                "single_coupon": request.get("single_coupon", ""),
                "SQUID_coupon": request["SQUID_coupon"],
                "structure_Rn_model_ohm": loop_rn,
                "branch_Rn_ohm": rn,
                "branch_Rn_low_ohm_at_nominal_area": round(low / area, 1),
                "branch_Rn_high_ohm_at_nominal_area": round(high / area, 1),
                "inferred_effective_branch_area_um2": round(area, 7),
                "equal_branch_parallel_model_Rn_ohm": round(rn / 2, 1),
                "reference_frequency_group_GHz": request["group"] if role == "qubit" else "",
                "target_frequency_GHz": "",
                "measured_structure_Rn_ohm": "",
                "test_temperature_K": "",
                "calibration_batch": "",
            }
        )
    if not (expected ^ drawn).is_empty():
        raise ValueError("Drawn junctions differ from the supplied two-branch coupon mapping")
    return result


def _layout_parameters(work, netlist, ports, bumps, bridges):
    from scpdk.package import check_extents, mask_paths

    routes = netlist["carrier_nets"]
    route_rows = []
    for role in sorted({row["role"] for row in routes}):
        subset = [row for row in routes if row["role"] == role]
        route_rows.append(
            {
                "role": role,
                "count": len(subset),
                "widths_um": sorted({row["width_um"] for row in subset}),
                "slots_um": sorted({row["slot_um"] for row in subset}),
                "min_length_um": round(min(row["length_um"] for row in subset), 3),
                "max_length_um": round(max(row["length_um"] for row in subset), 3),
            }
        )
    return {
        "die_size_um": check_extents({}, mask_paths(work)),
        "devices_by_role": dict(Counter(d["role"] for d in netlist["devices"])),
        "junction_branches": sum(d["junction_count"] for d in netlist["devices"]),
        "signal_pads": len(ports),
        "mated_ground_bump_pairs": len(bumps),
        "ground_bridges": len(bridges),
        "readout_group_sizes": [len(group) for group in netlist["readout_groups"]],
        "routes": route_rows,
    }


def prepare_data(work: Path, pdk, netlist, ports, bumps, bridges, variant):
    """Write process request, coupon mapping, label-corrected monitor and editable review tables."""
    from scpdk.io import ROOT, dump, load, unpack_reference
    from scpdk.layout import table
    from scpdk.monitor import check_monitor, position_reference_labels
    from scpdk.report import review_tables

    work, pdk = Path(work), Path(pdk).resolve()
    if ROOT.resolve() != pdk:
        raise ValueError("The loaded process package differs from the requested PDK")
    base = work / "layout-data"
    unpack_reference(work, "test-chip/")
    position_reference_labels(work / "test-chip")
    check_monitor(work / "test-chip")
    process = load(pdk / "technology/process.json")
    targets = _junction_inventory(work, pdk, netlist["devices"], process)
    table(base / "junction-targets.csv", targets)
    params = _layout_parameters(work, netlist, ports, bumps, bridges)
    dump(base / "package-parameters.json", params)
    dump(
        base / "process-request.json",
        {
            "profile": process,
            "platform_confirmed": False,
            "substrate": process["substrate"],
            "junction_calibration_batch": None,
            "junction_window_basis": (
                "The reference layer 2/0 matches the drawn SQUID. The reported structure value is "
                "the normal-state parallel resistance. Branch values assume equal junctions. "
                "At the model area (nominal RA divided by branch resistance), the two RA corners "
                "give the tabulated conditional resistance range. Equal-branch parallel resistance "
                "is a model value. Lot RA, effective area, measurement temperature and whole-loop "
                "resistance require platform calibration."
            ),
            "frequency_scope": (
                "The repeated qubit junction template came from reference device Q14. Its 4.8 GHz "
                "reference group is identified for traceability. The design-specific shunt and "
                "environment require a differential capacitance and frequency calculation."
            ),
            "test_monitor": (
                "Independent reference die with single-junction and SQUID Kelvin coupons, two "
                "through lines and a bridge crossing. Probe labels and coordinates are checked "
                "in both GDS and OASIS. Measurements and lot linkage are pending."
            ),
            "disposition": "engineering_review",
            "platform_review_required": [
                "Full platform DRC and mask layer signoff",
                "Substrate and metal stack",
                "Lot-specific junction calibration",
                "Bond compression, alignment and bridge clearance",
                "Package grounding and wire-bond reach",
            ],
        },
    )
    title = {
        "drive": "XY 驱动",
        "flux": "磁通控制",
        "feedline": "读出馈线",
        "resonator": "读出谐振器",
    }
    role_rows = [
        [
            title.get(row["role"], row["role"]),
            row["count"],
            " / ".join(f"{n:g}" for n in row["widths_um"]),
            " / ".join(f"{n:g}" for n in row["slots_um"]),
            f"{row['min_length_um']/1000:.2f}–{row['max_length_um']/1000:.2f}",
        ]
        for row in params["routes"]
    ]
    unique = {row["role"]: row for row in targets}
    coupon_rows = [
        [
            role,
            item["SQUID_coupon"],
            f"{item['structure_Rn_model_ohm']/1000:g}",
            f"{item['branch_Rn_low_ohm_at_nominal_area']/1000:.3f}–"
            f"{item['branch_Rn_high_ohm_at_nominal_area']/1000:.3f}",
        ]
        for key, role in [("qubit", "比特"), ("coupler", "耦合器")]
        if (item := unique.get(key))
    ]
    ra_low, ra_high = process["resistance_area_product_window_ohm_um2"]
    cj_low, cj_high = process["junction_capacitance_window_fF_per_um2"]
    dump(
        work / "review/parameter-tables.json",
        [
            {
                "title": "控制与读出线路",
                "caption": "长度范围取自本版载板各网的中心线。",
                "source": "layout-data/package-parameters.json",
                "columns": ["线路", "数量", "芯线宽（µm）", "缝隙（µm）", "长度范围（mm）"],
                "rows": role_rows,
            },
            {
                "title": "探针测试与结电阻",
                "caption": "整环两端正常态模型阻值按同版结图形对应测试券。单支范围按等支路与固定面积估算，实测温度与批次另填。",
                "source": "layout-data/junction-targets.csv",
                "columns": ["器件", "整环测试券", "整环模型（kΩ）", "单支定面积估算（kΩ）"],
                "rows": coupon_rows,
            },
            {
                "title": "结工艺请求与平台标定",
                "caption": "平台需返回同批次实测值、测量温度和片内均匀性。",
                "source": "layout-data/process-request.json",
                "columns": ["项目", "参考窗口", "复核方式"],
                "rows": [
                    ["电阻面积积", f"{ra_low}–{ra_high} Ω·µm²", "以同批单结标定有效面积"],
                    ["单位面积结电容", f"{cj_low}–{cj_high} fF/µm²", "将双支结电容计入差模模型"],
                    ["整环电阻", "双支路并联模型", "单列四线法实测电阻与温度"],
                    ["比特频率", "本版待提取", "复核本版差模电容、磁通工作点和批次结数据"],
                ],
            },
        ],
    )
    review_tables(work)
    return params
