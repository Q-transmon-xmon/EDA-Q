"""Dock content, filters and evidence navigation for one version of a layout."""

import io
import json
import zipfile
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QLineEdit,
    QScrollArea,
    QTableView,
)

from ._colors import ink
from ._i18n import add_option, bind, local_labels, tr
from ._mask_scene import MaskScene, rect_of, style
from ._theme import DIES, DIM, TEAL, TEXT, font, icon, label, pane, tool

KINDS = local_labels({"drc": "原厂 DRC", "xor": "掩膜差异", "net": "连通性", "error": "执行错误"})
STATUS = local_labels(
    {
        "not_requested": "未运行",
        "violations": "有违规",
        "clean": "通过",
        "backend_error": "执行错误",
    }
)
RED = "#ff987e"


def _rule(item):
    value = item["rule"]
    if item["kind"] == "xor" and value.endswith(" ↔ 设计"):
        return value.split(" ")[0] + tr(" ↔ 设计")
    return value


def _detail(item):
    if item["kind"] == "xor":
        return tr("{}  ·  差异面积 {} µm²", item["layer"], f"{item['area_um2']:.6g}")
    if item["kind"] == "net":
        for suffix in ("  ·  端点范围", "  ·  端点"):
            if item["detail"].endswith(suffix):
                return item["detail"].removesuffix(suffix) + tr(suffix)
    return item["detail"]


class Findings(QAbstractTableModel):
    headers = ("来源", "芯片", "规则 / 差异", "候选对象", "复查")

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return tr(self.headers[section])
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.rows[index.row()]
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 0:
            return ink(RED)
        if role == Qt.ItemDataRole.ToolTipRole:
            return _detail(item)
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                KINDS[item["kind"]],
                DIES.get(item["die"], "—"),
                _rule(item),
                ", ".join(item.get("objects", [])) or "—",
                tr(item["state"]),
            )[index.column()]
        return None


def _row(layout, key, value, color=TEXT):
    w, h = pane(False, 6, (11, 1, 11, 1))
    h.addWidget(label(key, DIM, 12))
    h.addStretch()
    h.addWidget(label(value, color, 12))
    layout.addWidget(w)


def _note(layout, text, color=DIM):
    value = label(text, color, 12)
    value.setWordWrap(True)
    value.setContentsMargins(11, 5, 11, 5)
    value.setTextFormat(Qt.TextFormat.PlainText)
    value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(value)


def _heading(layout, title):
    bar, h = pane(False, 6, (11, 6, 11, 6), "section")
    h.addWidget(label(title, TEXT, 13, False, True))
    layout.addWidget(bar)


class ReviewView:
    def __init__(self, window):
        self.w = window
        self.counters: dict[int, QLabel] = {}
        self.scene = None
        self.archive = b""
        self.previous = None
        self.comparison = ""
        self.left = QScrollArea()
        self.left.setMinimumWidth(208)
        self.left.setWidgetResizable(True)
        self.left.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.controls, layout = pane(False, 5)
        self.frame = QComboBox()
        for name, key in (
            (tr("双片装配"), "assembly"),
            (tr("量子芯片掩膜"), "quantum"),
            (tr("载片掩膜"), "carrier"),
        ):
            add_option(self.frame, name, key)
        self.frame.currentIndexChanged.connect(self.frame_changed)
        self.format = QComboBox()
        self.format.addItems(["OASIS", "GDS"])
        self.format.currentIndexChanged.connect(self.format_changed)
        layout.addWidget(self.frame)
        layout.addWidget(self.format)
        self.bottom, v = pane(True)
        row, h = pane(False, 5, (8, 2, 7, 2), "bar")
        self.total = label("", TEXT, 12, False, True)
        h.addWidget(self.total)
        self.kind = QComboBox()
        add_option(self.kind, tr("全部问题"), "")
        for key, title in KINDS.items():
            add_option(self.kind, title, key)
        add_option(self.kind, tr("仅新增"), "new")
        h.addWidget(self.kind)
        self.search = QLineEdit()
        self.search.setMinimumWidth(55)
        bind(self.search, "setPlaceholderText", tr("规则、芯片或对象"))
        h.addWidget(self.search, 1)
        self.prev = tool("up", "", tr("上一条"), lambda: self.step(-1))
        self.next = tool("down", "", tr("下一条"), lambda: self.step(1))
        h.addWidget(self.prev)
        h.addWidget(self.next)
        self.collapse = tool("down", "", tr("收放问题区   Ctrl+J"), self.toggle)
        h.addWidget(self.collapse)
        v.addWidget(row)
        self.table = QTableView()
        self.model = Findings()
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setFont(font(12))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(26)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 99), (1, 88), (3, 116), (4, 70)):
            self.table.setColumnWidth(col, width)
        self.table.setFixedHeight(136)
        self.table.doubleClicked.connect(lambda idx: self.locate(idx.row()))
        self.table.activated.connect(lambda idx: self.locate(idx.row()))
        self.table.selectionModel().currentRowChanged.connect(lambda cur, _: self.locate(cur.row()))
        v.addWidget(self.table)
        self.kind.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(self.filter)

    def invalidate(self, reset=False):
        self.counters.clear()
        self.scene = None
        self.w.canvas.masks = None
        self.archive = b""
        if reset:
            self.previous = None
        self.filter()
        self.w.save_review.setEnabled(False)

    def install(self, report, paths, archive, source):
        scene = MaskScene(report, paths)
        self.scene = scene
        self.w.canvas.masks = scene
        scene.highlight = self.w.canvas.selected
        self.archive = archive
        self.source = source
        self.w.save_review.setEnabled(True)
        self.frame.setCurrentIndex(0)
        self.format.setCurrentIndex(0)
        self.kind.setCurrentIndex(0)
        self.search.clear()
        self.table.setVisible(True)
        self.collapse.setIcon(icon("down", DIM))
        self.w.canvas.cameras.pop("mask", None)
        self.comparison = ""
        decks = tuple(sorted((k, v["deck_sha256"]) for k, v in report["process_drc"].items()))
        scope = (report["pdk_revision"], report["profile"], source, decks)
        comparable = (
            self.previous and self.previous[0] == scope and report["drc_status"] != "backend_error"
        )
        before = self.previous[1].copy() if comparable and self.previous is not None else Counter()
        newer = 0
        for item in report["issues"]:
            item["state"] = "—"
            if comparable:
                if before[item["id"]]:
                    item["state"] = "保留"
                    before[item["id"]] -= 1
                else:
                    item["state"] = "新增"
                    newer += 1
        if comparable:
            self.comparison = tr(
                "新增 {}    消失 {}    保留 {}",
                newer,
                sum(before.values()),
                len(report["issues"]) - newer,
            )
        if comparable and self.previous is not None:
            buffer = io.BytesIO(archive)
            with zipfile.ZipFile(buffer, "a", compression=zipfile.ZIP_DEFLATED) as evidence:
                comparison = {
                    "previous_layout_revision": self.previous[2],
                    "layout_revision": report["layout_revision"],
                    "disappeared": list(before.elements()),
                    "current": [{"id": r["id"], "state": r["state"]} for r in report["issues"]],
                }
                evidence.writestr(
                    "comparison.json", json.dumps(comparison, ensure_ascii=False, indent=2)
                )
            self.archive = buffer.getvalue()
        if report["drc_status"] != "backend_error":
            self.previous = (
                scope,
                Counter(i["id"] for i in report["issues"]),
                report["layout_revision"],
            )
        self.filter()
        self.layers()
        self.w.mode("mask")
        if not report["issues"]:
            self.toggle()

    def layers(self):
        scene = self.scene
        assert scene is not None
        report = scene.report
        panel, v = pane(True, 5)
        _heading(v, tr("验证结果"))
        _row(
            v, tr("对照来源"), tr("外部文件") if report["source"] == "external" else tr("当前工程")
        )
        if self.source:
            folder = label(Path(self.source).name, TEAL, 11)
            bind(folder, "setToolTip", str(self.source))
            folder.setContentsMargins(11, 0, 11, 0)
            folder.setMinimumWidth(0)
            folder.setMaximumWidth(210)
            v.addWidget(folder)
        _row(
            v,
            tr("掩膜差集"),
            tr("一致") if report["mask_match"] else tr("有差异"),
            TEAL if report["mask_match"] else RED,
        )
        for c in report["extracted_connectivity"]:
            text = tr("{} 网  ·  ", c["nets_checked"]) + (tr("通过") if c["passed"] else tr("异常"))
            _row(v, c["format"].upper() + tr(" 回读"), text, TEAL if c["passed"] else RED)
        status = report["drc_status"]
        _row(
            v,
            tr("原厂 DRC"),
            STATUS[status],
            TEAL if status == "clean" else DIM if status == "not_requested" else RED,
        )
        for die, res in report["process_drc"].items():
            _row(
                v,
                DIES[die],
                tr("{} 条", res["violations"]) if "violations" in res else tr("执行错误"),
            )
        for die, title in DIES.items():
            _heading(v, title + tr("  /  工艺层"))
            for index, layer in enumerate(scene.layers):
                if layer["die"] != die:
                    continue
                text, color = style(layer)
                row, h = pane(False, 4, (7, 0, 10, 0))
                b = tool(
                    "eye",
                    layer["pair"] + "   " + text,
                    tr("显示或隐藏该工艺层"),
                    lambda on, i=index: self.toggle_layer(i, on),
                    True,
                    color,
                )
                b.setChecked(index in scene.visible)
                h.addWidget(b)
                h.addStretch()
                count = label("", color, 11, True)
                h.addWidget(count)
                self.counters[index] = count
                v.addWidget(row)
        self.format_changed()
        if self.comparison:
            _heading(v, tr("与上次同范围验证对照"))
            _note(v, self.comparison, TEAL)
        if report["extracted_connectivity"][0]["transitions_checked"]:
            for item in report["extracted_connectivity"]:
                _row(
                    v,
                    item["format"].upper() + tr(" 跨片连接"),
                    f"{item['connected_transitions']} / {item['transitions_checked']}",
                )
        _note(v, tr("图层编号为层号 / 数据类型，右侧为合并多边形数。红色区域表示几何差异。"))
        if report["process_drc"]:
            _note(v, tr("原厂规则检查使用 OASIS。"))
        v.addStretch()
        v.addWidget(
            tool(
                "run",
                tr("按上次设置复查"),
                tr("按当前设计和上次验证范围复查   Ctrl+R"),
                self.w.editor.repeat_review,
            )
        )
        v.addWidget(tool("save", tr("保存验证证据"), tr("保存报告、掩膜及原始证据"), self.save))
        self.left.setWidget(panel)

    def toggle_layer(self, i, on):
        if self.scene:
            (self.scene.visible.add if on else self.scene.visible.discard)(i)
            self.w.canvas.update()

    def frame_changed(self):
        if self.scene and self.w.canvas.mode == "mask" and "mask" in self.w.canvas.cameras:
            self.scene.switch(self.w.canvas, self.frame.currentData())
            self.w.inspect(self.w.canvas.selected)

    def format_changed(self):
        if self.scene:
            self.scene.format = "gds" if self.format.currentIndex() == 1 else "oas"
            for index, counter in self.counters.items():
                bind(counter, "setText", str(self.scene.layers[index]["counts"][self.scene.format]))
            self.w.canvas.update()

    def filter(self):
        rows = self.scene.report["issues"] if self.scene else []
        kind = self.kind.currentData()
        text = self.search.text().strip().lower()
        self.model.beginResetModel()
        self.model.rows = [
            row
            for row in rows
            if (not kind or kind == row["kind"] or (kind == "new" and row["state"] == "新增"))
            and text
            in " ".join(
                [
                    _rule(row),
                    _detail(row),
                    row["die"],
                    DIES.get(row["die"], ""),
                    *row.get("objects", []),
                ]
            ).lower()
        ]
        self.model.endResetModel()
        count = len(self.model.rows)
        bind(
            self.total,
            "setText",
            tr("问题  {} / {}", count, len(rows)) if rows else tr("未发现问题"),
        )
        if self.scene and self.scene.marker and self.scene.marker not in self.model.rows:
            self.scene.marker = None
            if self.w.canvas.mode == "mask":
                self.w.inspect(self.w.canvas.selected)
                self.w.canvas.update()
        self.prev.setEnabled(bool(count))
        self.next.setEnabled(bool(count))

    def step(self, offset):
        if not self.model.rows:
            return
        row = self.table.currentIndex().row()
        index = (
            (row + offset) % len(self.model.rows)
            if row >= 0
            else (0 if offset > 0 else len(self.model.rows) - 1)
        )
        if index == row:
            self.locate(index)
        self.table.selectRow(index)

    def locate(self, row):
        if not self.scene or row < 0 or row >= len(self.model.rows):
            return
        item = self.model.rows[row]
        scene = self.scene
        if item.get("format"):
            self.format.setCurrentIndex(int(item["format"] == "gds"))
        elif item["kind"] == "drc":
            self.format.setCurrentIndex(0)
        if not scene.included(item["die"]):
            self.frame.setCurrentIndex(0)
        scene.marker = item
        scene.highlight = None
        names = item.get("objects", [])
        canvas = self.w.canvas
        if names:
            self.w.select(names[0])
        else:
            self.w.inspect(canvas.selected)
        if "bbox" in item:
            scene.focus(canvas, rect_of(item), 3.4)
        elif names:
            canvas.focus_item()
        else:
            canvas.update()
            self.w.message(tr("此项仅有报告文字，无坐标或关联对象"), True)

    def inspect(self, layout):
        assert self.scene is not None
        item = self.scene.marker
        if not item:
            return
        _heading(layout, KINDS[item["kind"]] + "  /  " + DIES.get(item["die"], tr("工程")))
        _note(layout, _rule(item), RED)
        _note(layout, _detail(item), TEXT)
        if "bbox" in item:
            pt = rect_of(item).center()
            _row(layout, tr("装配中心"), f"{pt.x():.9g}, {pt.y():.9g} µm")
            sign = -1 if self.scene.report["dies"].get(item["die"], {}).get("mirror_x") else 1
            _row(layout, tr("掩膜中心"), f"{pt.x()*sign:.9g}, {pt.y():.9g} µm")
        else:
            _note(layout, tr("报告未提供可转换的顶层坐标。"))
        if item.get("report"):
            _note(layout, tr("来源  ") + item["report"] + "  ·  OASIS")
        if item.get("objects"):
            _note(layout, tr("关联候选   ") + "、".join(item["objects"]))
            for name in item["objects"]:
                layout.addWidget(
                    tool(
                        "center",
                        tr("返回设计并定位 ") + name,
                        tr("编辑对应设计输入"),
                        lambda _, n=name: self.edit(n),
                    )
                )
        else:
            _note(layout, tr("未匹配到设计对象，所选对象与问题无确定关联。"))

    def edit(self, name):
        self.w.mode("layout")
        self.w.locate(name)

    def toggle(self):
        on = self.table.isHidden()
        self.table.setVisible(on)
        self.collapse.setIcon(icon("down" if on else "up", DIM))

    def save(self):
        if not self.archive:
            return
        file, _ = QFileDialog.getSaveFileName(
            self.w, tr("保存验证证据"), str(Path.home() / "review.zip"), "ZIP (*.zip)"
        )
        if file:
            try:
                Path(file).write_bytes(self.archive)
            except OSError as exc:
                self.w.editor.warn(exc)
            else:
                self.w.message(tr("已保存验证证据   ·   ") + file)
