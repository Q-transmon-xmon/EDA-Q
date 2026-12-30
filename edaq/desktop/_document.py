"""Transactional edits of the portable recipe. No widget state or geometry on disk."""

import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from edaq.layout.placement import infer_grid_positions, place_topology
from edaq.layout.project import LayoutProject
from edaq.topology import custom_topology, generate_topology

from ._i18n import tr

MODELS = {"reference": "test.island", "qfoundry": "qfoundry.fixed_qubit"}


def model_choices(backend, *, edge=False):
    """Models handled by the dual-die editor, restricted to the selected provider."""
    if backend == "reference":
        return ("floating_bridge",) if edge else (MODELS[backend],)
    if backend == "qfoundry":
        return ("floating_bridge", "squid_bridge") if edge else (MODELS[backend], "qfoundry.squid")
    raise ValueError(tr("不支持的器件库"))


def graph_of(doc):
    return infer_grid_positions(custom_topology(**doc["topology"]))


def make_project(
    name="Grid_09", rows=3, columns=3, backend="reference", pitch=0.003, connected=True
):
    graph = generate_topology("grid", rows=rows, columns=columns)
    return LayoutProject(
        {
            "schema_version": 2,
            "name": name,
            "topology": {
                "nodes": graph.nodes,
                "positions": graph.positions,
                "edges": graph.edges if connected else [],
            },
            "profiles": {
                backend: {
                    "backend": backend,
                    "model": MODELS[backend],
                    "coupler": "floating_bridge",
                    "pitch_m": pitch,
                }
            },
        }
    )


def edge_records(doc, profile):
    spec = doc["profiles"][profile]
    overrides = {frozenset(o["edge"]): o for o in spec.get("couplings", [])}
    result = {}
    nodes = doc["topology"]["nodes"]
    for i, pair in enumerate(doc["topology"].get("edges", [])):
        record = dict(overrides.pop(frozenset(pair), {}))
        record.setdefault("edge", pair)
        name = record.setdefault("name", f"C{i:03d}")
        if name in result or name in nodes or not isinstance(name, str) or not name:
            raise ValueError(tr("耦合器名称冲突或缺失 · {}", name))
        result[name] = record
    if overrides or len({frozenset(o["edge"]) for o in spec.get("couplings", [])}) != len(
        spec.get("couplings", [])
    ):
        raise ValueError(tr("耦合器覆盖项重复或没有对应的拓扑边"))
    return result


def logical_snapshot(doc, profile):
    graph = graph_of(doc)
    items: dict[str, dict[str, Any]] = {
        n: {"role": "qubit", "chip": "quantum", "links": [], "attrs": {}} for n in graph.nodes
    }
    for name, record in edge_records(doc, profile).items():
        a, b = record["edge"]
        items[name] = {"role": "coupler", "chip": "quantum", "links": [a, b], "attrs": {}}
        items[a]["links"].append(name)
        items[b]["links"].append(name)
    return {"items": items, "positions": graph.positions, "checks": [], "size": {}}


def _next_name(prefix, existing, digits):
    i = 0
    while f"{prefix}{i:0{digits}d}" in existing:
        i += 1
    return f"{prefix}{i:0{digits}d}"


def _check_point(p):
    if len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in p):
        raise ValueError(tr("坐标必须是两个有限数值"))


def _validated(project, profile):
    doc = project.document
    if doc["schema_version"] != 2:
        raise ValueError(tr("请打开 schema_version 为 2 的布局工程"))
    spec = doc["profiles"][profile]
    if spec["backend"] not in MODELS:
        raise ValueError(tr("桌面编辑器当前支持 reference 和 qfoundry 工程配置"))
    if not isinstance(profile, str) or not profile:
        raise ValueError(tr("工程配置名不能为空"))
    if not all(isinstance(spec.get(k), str) and spec[k] for k in ("model", "coupler")):
        raise ValueError(tr("工程缺少量子比特或耦合器模型"))
    devices = spec.get("devices", {})
    if not isinstance(devices, dict) or any(
        not isinstance(d, dict)
        or not isinstance(d.get("model", spec["model"]), str)
        or not isinstance(d.get("options", {}), dict)
        for d in devices.values()
    ):
        raise ValueError(tr("器件配置应包含模型名和参数字典"))
    routing = spec.get("routing", {})
    if not isinstance(routing, dict) or not isinstance(
        routing.get("readout_frequencies", {}), dict
    ):
        raise ValueError(tr("布线与读取频率配置必须使用字典"))
    graph = graph_of(doc)
    if not graph.nodes or any(not isinstance(n, str) or not n.strip() for n in graph.nodes):
        raise ValueError(tr("工程需要具有有效名称的量子比特节点"))
    for p in graph.positions.values():
        _check_point(p)
    logical_snapshot(doc, profile)
    if "placement_m" in spec:
        placements = spec["placement_m"]
        if set(placements) != set(graph.nodes):
            raise ValueError(tr("物理位置必须覆盖全部节点"))
        for p in placements.values():
            _check_point(p)
        if len(set(map(tuple, placements.values()))) != len(graph.nodes):
            raise ValueError(tr("两个节点不能占用同一个物理位置"))
    return project


class Document:
    """One history entry per committed operation. Derived views are never authoritative."""

    def __init__(self, project, profile=None, path=None):
        profiles = project.document["profiles"]
        active = profile or next(
            (k for k, s in profiles.items() if s.get("backend") in MODELS), None
        )
        if not isinstance(active, str) or active not in profiles:
            raise ValueError(tr("找不到可编辑的工程配置"))
        self.profile = active
        self.project = _validated(project, self.profile)
        self.path = Path(path) if path else None
        self.saved = project
        self.past = []
        self.future = []
        self.revision = 0

    @classmethod
    def load(cls, path, profile=None):
        return cls(LayoutProject.load(path), profile, path)

    @property
    def dirty(self):
        return self.project != self.saved

    @property
    def spec(self):
        return self.project.document["profiles"][self.profile]

    def save(self, path):
        dest = Path(path)
        # Keep the original file and the dirty indicator on every failed write.
        with NamedTemporaryFile(dir=dest.parent, delete=False, suffix=".tmp") as stream:
            tmp = Path(stream.name)
        try:
            self.project.save(tmp)
            if LayoutProject.load(tmp).document != self.project.document:
                raise ValueError(tr("工程保存后的内容不一致"))
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        self.saved = self.project
        self.path = dest

    def _commit(self, doc):
        candidate = _validated(LayoutProject(doc), self.profile)
        if candidate.document == self.project.document:
            return False
        self.past.append(self.project)
        self.past = self.past[-100:]
        self.future.clear()
        self.project = candidate
        self.revision += 1
        return True

    def history(self, redo=False):
        src, dst = (self.future, self.past) if redo else (self.past, self.future)
        if not src:
            return False
        dst.append(self.project)
        self.project = src.pop()
        self.revision += 1
        return True

    def edit(self, op, name="", point=None, other=""):
        doc = self.project.document
        graph = graph_of(doc)
        spec = doc["profiles"][self.profile]
        if len(doc["profiles"]) > 1:
            raise ValueError(
                tr("工程包含多个工艺配置。请先用“另存当前配置”建立独立副本，再更改节点或连接。")
            )
        edges = edge_records(doc, self.profile)
        if op == "add":
            _check_point(point)
            name = _next_name("Q", set(graph.nodes) | set(edges), 2)
            graph = graph.add_node(name, point)
            if "placement_m" in spec:
                spec["placement_m"][name] = place_topology(graph, pitch=spec["pitch_m"])[name]
        elif op == "move":
            _check_point(point)
            if name not in graph.nodes:
                raise ValueError(tr("请选择量子比特节点"))
            graph = custom_topology(
                nodes=graph.nodes, edges=graph.edges, positions={**graph.positions, name: point}
            )
        elif op == "connect":
            graph = graph.add_edges([(name, other)])
            n = _next_name("C", set(graph.nodes) | set(edges), 3)
            edges[n] = {"edge": [name, other], "name": n}
            name = n
        elif op == "delete" and name in edges:
            graph = graph.remove_edge(*edges.pop(name)["edge"])
            name = graph.nodes[0]
        elif op == "delete" and name in graph.nodes:
            if len(graph.nodes) == 1:
                raise ValueError(tr("工程至少保留一个节点。可以新建单节点工程。"))
            graph = graph.remove_node(name)
            edges = {k: v for k, v in edges.items() if name not in v["edge"]}
            spec.get("placement_m", {}).pop(name, None)
            spec.get("devices", {}).pop(name, None)
            spec.get("routing", {}).get("readout_frequencies", {}).pop(name, None)
            name = graph.nodes[0]
        else:
            raise ValueError(tr("请选择拓扑节点或耦合边"))
        if op in ("connect", "delete"):
            spec["couplings"] = list(edges.values())
        doc["topology"] = {"nodes": graph.nodes, "positions": graph.positions, "edges": graph.edges}
        self._commit(doc)
        return name

    def configure(self, name, pitch_m, algorithm, *, package_layout=None, bumps=None):
        doc = self.project.document
        spec = doc["profiles"][self.profile]
        if algorithm not in ("geosynth", "bands"):
            raise ValueError(tr("未知布线算法"))
        spec["pitch_m"] = pitch_m
        spec.setdefault("routing", {})["algorithm"] = algorithm
        if package_layout is not None:
            if package_layout not in ("auto", "two_sides", "four_sides"):
                raise ValueError(tr("封装出线方式无效"))
            if package_layout == "four_sides" and spec["routing"].get("layout") == "fixed_v1":
                raise ValueError(tr("fixed_v1 仅适用两侧出线"))
            spec["routing"]["package_layout"] = package_layout
        if bumps is True:
            if spec["backend"] != "qfoundry":
                raise ValueError(tr("所选 PDK 缺少铟柱和凸点下金属映射"))
            spec.setdefault("ground_bumps", {})
        elif bumps is False:
            spec.pop("ground_bumps", None)
        doc["name"] = name
        self._commit(doc)

    def place(self, name, point):
        doc = self.project.document
        spec = doc["profiles"][self.profile]
        if point is None:
            spec.pop("placement_m", None)
        else:
            _check_point(point)
            if name not in doc["topology"]["nodes"]:
                raise ValueError(tr("只能放置量子比特"))
            spec.setdefault("placement_m", place_topology(graph_of(doc), pitch=spec["pitch_m"]))[
                name
            ] = point
        self._commit(doc)

    def model(self, name):
        data = self.project.document
        if name in data["topology"]["nodes"]:
            return self.spec.get("devices", {}).get(name, {}).get("model", self.spec["model"])
        return edge_records(data, self.profile)[name].get("model", self.spec["coupler"])

    def assign_model(self, name, model):
        data = self.project.document
        spec = data["profiles"][self.profile]
        edge = name not in data["topology"]["nodes"]
        if model not in model_choices(spec["backend"], edge=edge):
            raise ValueError(tr("所选工艺不支持该器件模型"))
        if self.model(name) == model:
            return
        if edge:
            edges = edge_records(data, self.profile)
            edges[name]["model"] = model
            spec["couplings"] = list(edges.values())
        else:
            spec.setdefault("devices", {}).setdefault(name, {})["model"] = model
        self._commit(data)
        return name

    def parameters(self, name, values):
        doc = self.project.document
        spec = doc["profiles"][self.profile]
        if name not in doc["topology"]["nodes"]:
            raise ValueError(tr("未找到器件"))
        keys = {"island_width", "island_height", "island_gap"}
        if values.keys() - keys or any(
            type(v) not in (float, int) or not math.isfinite(v) or v <= 0 for v in values.values()
        ):
            raise ValueError(tr("器件尺寸必须为正的有限数值"))
        opts = spec.setdefault("devices", {}).setdefault(name, {}).setdefault("options", {})
        for k in keys:
            opts.pop(k, None)
        opts.update(values)
        self._commit(doc)
