"""Non-modal, selection-bound workbench for screening, native tasks and evidence."""

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ._colors import ink, style_widget
from ._i18n import add_option, bind, local_labels, tr
from ._study import LOCAL_RATIONALE, proposal_template, subject
from ._study_plots import AMBER, BLUE, IslandView, Trace
from ._theme import DIES, DIM, ROLES, TEAL, TEXT, font, glyph, label, line, pane, tool

TASKS = local_labels(
    {
        "circuit": "能谱与相干时间",
        "tune": "候选调优",
        "validate": "整片重建检查",
        "verify": "Harness 复核当前设计",
        "prepare": "电磁预检",
        "mesh": "生成 Palace 网格",
        "solve": "原生静电求解",
    }
)


def _note(text, color=DIM):
    w = label(text, color, 12)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    w.setMinimumWidth(80)
    return w


class StudyTable(QTableWidget):
    _headings: tuple


class StudyCell(QTableWidgetItem):
    _source: object
    _ink: str


def _table(names):
    t = StudyTable(0, len(names))
    t._headings = names
    t.setHorizontalHeaderLabels(names)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(29)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    t.horizontalHeader().setFixedHeight(30)
    t.setFont(font(12))
    return t


def _row(table, values, color=TEXT):
    i = table.rowCount()
    table.insertRow(i)
    for j, value in enumerate(values):
        item = StudyCell(str(value))
        item._source = value
        item._ink = color
        item.setForeground(ink(color))
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setToolTip(str(value))
        table.setItem(i, j, item)


def _button(icon, text, fn, primary=False):
    b = tool(icon, text, text, lambda checked=False: fn(), color="#122f32" if primary else TEXT)
    b.setObjectName("run" if primary else "value")
    return b


def _form(v, fields):
    form = QFormLayout()
    form.setVerticalSpacing(6)
    form.setHorizontalSpacing(9)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    values = {}
    for key, title, value, unit, low, high, decimals, step in fields:
        box = QDoubleSpinBox()
        box.setDecimals(decimals)
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setValue(value)
        bind(box, "setSuffix", " " + unit if unit else "")
        box.setKeyboardTracking(False)
        bind(box, "setAccessibleName", title)
        form.addRow(label(title, DIM, 12), box)
        values[key] = box
    v.addLayout(form)
    return values


def _split():
    page, h = pane(False, 1)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFixedWidth(304)
    left, v = pane(True, 8, (14, 12, 14, 12))
    scroll.setWidget(left)
    h.addWidget(scroll)
    divider = line(True)
    divider.setMaximumHeight(16777215)
    divider.setMinimumHeight(0)
    h.addWidget(divider)
    right, r = pane(True, 9, (13, 12, 15, 12))
    h.addWidget(right, 1)
    return page, v, r


class StudyWindow(QDialog):
    def __init__(self, ui, name):
        super().__init__(ui)
        self.ui = ui
        self.editor = ui.editor
        self.target = subject(self.editor.doc, ui.data, name)
        self.name = name
        self.item = ui.items[name]
        self.qubit = self.item["role"] == "qubit" and "island_width" in self.item["attrs"]
        self.report = None
        self.validated = None
        self.em = None
        self.cap_source = None
        self.comparison = None
        self.records = []
        self.started = 0.0
        bind(self, "setWindowTitle", tr("器件研究    ·    {}    —    EDA-Q", name))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1150, 760)
        self.setMinimumSize(970, 610)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        head, h = pane(False, 9, (16, 8, 12, 8), "header")
        title, color, sym = ROLES[self.item["role"]]
        h.addWidget(glyph(sym, color, 25))
        h.addWidget(label(name, TEXT, 18, True, True))
        h.addWidget(
            label(
                title
                + "    /    "
                + DIES[self.item["chip"]]
                + "    /    "
                + self.target["profile"],
                DIM,
                13,
            )
        )
        h.addStretch()
        h.addWidget(label("LAYOUT   " + self.target["layout"][:12], DIM, 12, True))
        h.addWidget(tool("center", tr("定位原件"), tr("返回工作台定位"), self.locate))
        root.addWidget(head)
        bar, nav = pane(False, 1, (6, 0, 12, 0), "bar")
        self.pages = QStackedWidget()
        self.tabs = []
        for idx, (key, title, make) in enumerate(
            (
                ("wave", tr("等效电路与调优"), self._circuit),
                ("layers", tr("电磁提取"), self._electromagnetic),
                ("check", tr("任务与证据"), self._records),
            )
        ):
            self.pages.addWidget(make())
            b = tool(key, title, title, lambda _, i=idx: self.tab(i), True)
            b.setObjectName("tab")
            b.setFixedHeight(37)
            self.tabs.append(b)
            nav.addWidget(b)
        self.tabs[0].setEnabled(self.qubit)
        bind(self.tabs[0], "setToolTip", tr("选中量子比特以使用单模 Transmon 模型"))
        nav.addStretch()
        nav.addWidget(label(tr("局部研究    /    不含工艺放行"), DIM, 12))
        root.addWidget(bar)
        root.addWidget(self.pages, 1)
        footer, f = pane(False, 8, (14, 5, 12, 5), "status")
        self.message = _note("")
        self.stop = tool("stop", tr("取消任务"), tr("取消当前后台任务"), self.editor.cancel_job)
        self.stop.hide()
        self.folder = tool("home", tr("证据目录"), tr("打开最近任务目录"), self.open_folder)
        self.folder.setEnabled(False)
        f.addWidget(self.message, 1)
        f.addWidget(self.stop)
        f.addWidget(self.folder)
        root.addWidget(footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.tab(0 if self.qubit else 1)
        saved = self.editor.calibrations.get((self.target["layout"], name))
        if saved and self.qubit:
            for key, box in self.inputs.items():
                box.setValue(saved[key])
            self.cap_source = saved["cap_source"]
            self.comparison = saved["comparison"]
            if saved.get("em"):
                self.backend.setCurrentIndex(self.backend.findData(saved["em"]["backend"]))
                for k, field in self.em_inputs.items():
                    field.setValue(saved["em"][k])
            bind(
                self.origin,
                "setText",
                tr("沿用本次会话的候选估算电容。采纳只写入岛宽，请重新提取电容验证。"),
            )
        self.status(tr("已锁定所选对象。修改工程将关闭本次研究，已完成的任务文件仍保留。"))

    def tab(self, index):
        for j, b in enumerate(self.tabs):
            b.setChecked(j == index)
        self.pages.setCurrentIndex(index)

    def locate(self):
        self.hide()
        self.ui.mode("layout")
        self.ui.locate(self.name)

    def status(self, text, error=False):
        bind(self.message, "setText", text[:175])
        bind(self.message, "setToolTip", text)
        style_widget(
            self.message, "color:" + ("#ff9683" if error else DIM) + ";background:transparent;"
        )

    def _circuit(self):
        page, v, r = _split()
        v.addWidget(label(tr("单模 Transmon"), TEAL, 14, False, True))
        self.origin = _note(
            tr("基准总电容和有效结能量为输入假设。固定部分以外的电容随岛宽线性变化。")
        )
        v.addWidget(self.origin)
        self.inputs = _form(
            v,
            (
                ("cap_ff", tr("基准总电容"), 70, "fF", 0.001, 10000, 4, 1),
                ("fixed_ff", tr("固定部分"), 5, "fF", 0, 9999, 3, 0.5),
                ("ej_ghz", tr("有效 EJ / h"), 15, "GHz", 0.001, 500, 4, 0.1),
                ("charge", tr("偏置电荷 ng"), 0, "", -0.5, 0.5, 3, 0.01),
                ("quality", tr("有效 Q"), 2000000, "", 1, 1e10, 0, 100000),
                ("dephase", tr("纯退相干率"), 5000, "/s", 0, 1e9, 1, 100),
            ),
        )
        v.addWidget(line())
        v.addWidget(label(tr("设计目标"), TEAL, 13, False, True))
        self.inputs.update(
            _form(
                v,
                (
                    ("goal", tr("目标 f01"), 5, "GHz", 0.001, 100, 5, 0.05),
                    ("tol_mhz", tr("允许偏差"), 10, "MHz", 0.001, 5000, 3, 1),
                ),
            )
        )
        self.method = QComboBox()
        for s, k in (
            (tr("QSteer  ·  本地解析建议"), "local"),
            (tr("QSteer  ·  智能体提案文件"), "agent"),
            (tr("QSteer  ·  已配置模型"), "chat"),
            (tr("坐标搜索"), "coordinate"),
        ):
            add_option(self.method, s, k)
        v.addWidget(self.method)
        self.model = QLineEdit()
        bind(self.model, "setPlaceholderText", tr("原 QSteer 客户端的模型名"))
        self.model.hide()
        v.addWidget(self.model)
        row, h = pane(False, 5)
        self.trials = QSpinBox()
        self.trials.setRange(2, 51)
        self.trials.setValue(12)
        bind(self.trials, "setSuffix", tr(" 次"))
        h.addWidget(label(tr("评估上限"), DIM, 12))
        h.addWidget(self.trials, 1)
        h.addWidget(tool("export", tr("导出任务"), tr("保存智能体任务 JSON"), self.export_task))
        v.addWidget(row)
        row, h = pane(False, 5)
        self.solve = _button("wave", tr("计算当前"), lambda: self.run("circuit"))
        self.tune = _button("run", tr("运行调优"), self.optimize, True)
        h.addWidget(self.solve, 1)
        h.addWidget(self.tune, 1)
        v.addWidget(row)
        v.addWidget(_button("check", tr("Harness 复核当前设计"), lambda: self.run("verify")))
        v.addStretch()
        self.controls = page.findChild(QScrollArea)
        strip, h = pane(False, 12, (12, 9, 8, 10), "band")
        self.numbers: list[QLabel] = []
        for txt in (tr("最优 f01   /   GHz"), tr("非谐性   /   MHz"), "T1   /   µs", "T2   /   µs"):
            cell, c = pane(True, 4)
            style_widget(cell, "background:transparent")
            c.addWidget(label(txt, DIM, 12))
            metric = label("—", TEAL if not self.numbers else TEXT, 20, True, True)
            c.addWidget(metric)
            self.numbers.append(metric)
            h.addWidget(cell, 1)
        r.addWidget(strip)
        plots, h = pane(False, 8)
        self.shape = IslandView(self.item)
        self.plot = Trace()
        h.addWidget(self.shape, 4)
        h.addWidget(self.plot, 6)
        r.addWidget(plots, 5)
        row, h = pane(False)
        h.addWidget(label(tr("候选对照"), TEXT, 14, False, True))
        h.addStretch()
        self.summary = label(tr("岛宽搜索范围  ±25%    ·    栅格  1 nm"), DIM, 12)
        h.addWidget(self.summary)
        r.addWidget(row)
        self.trials_table = _table(
            (
                tr("轮次"),
                tr("岛宽 / µm"),
                tr("总电容 / fF"),
                "f01 / GHz",
                tr("偏差 / MHz"),
                tr("相对偏差"),
                tr("评估"),
            )
        )
        self.trials_table.setMinimumHeight(110)
        self.trials_table.currentCellChanged.connect(
            lambda row, col, old_row, old_col: self.choose(row) if row != old_row else None
        )
        self.plot.picked.connect(self.trials_table.selectRow)
        r.addWidget(self.trials_table, 4)
        self.compare_text = _note("", BLUE)
        self.compare_text.hide()
        r.addWidget(self.compare_text)
        self.reason = _note("")
        self.reason.setMinimumHeight(32)
        self.reason.setMaximumHeight(48)
        r.addWidget(self.reason)
        row, h = pane(False, 9)
        self.check = _button("check", tr("检查候选"), self.validate)
        self.adopt = _button("arrow", tr("采纳宽度"), self.accept_width, True)
        h.addWidget(_note(tr("先重建整片，再决定是否采纳。Ctrl+Z 撤销。")), 1)
        h.addWidget(self.check)
        h.addWidget(self.adopt)
        r.addWidget(row)
        for key, box in self.inputs.items():
            box.valueChanged.connect(lambda _, k=key: self.reset_screen(k))
        self.method.currentIndexChanged.connect(self.change_method)
        self.model.textChanged.connect(lambda: self.reset_screen())
        self.trials.valueChanged.connect(lambda: self.reset_screen())
        self.reset_screen()
        return page

    def change_method(self):
        self.model.setVisible(self.method.currentData() == "chat")
        bind(
            self.tune,
            "setText",
            tr(" 导入并评估") if self.method.currentData() == "agent" else tr(" 运行调优"),
        )
        self.reset_screen()

    def reset_screen(self, key=None):
        if key in ("cap_ff", "fixed_ff"):
            self.cap_source = None
            bind(self.origin, "setText", tr("输入假设。固定部分以外的电容随岛宽线性变化。"))
        self.report = None
        self.validated = None
        self.compare_text.hide()
        self.trials_table.setRowCount(0)
        self.check.setEnabled(False)
        self.adopt.setEnabled(False)
        self.shape.preview()
        self.plot.points = []
        self.plot.update()
        for metric in self.numbers:
            bind(metric, "setText", "—")
        bind(
            self.reason,
            "setText",
            tr("当前使用单模模型和给定的电路参数。")
            + (
                tr("参考工艺的结为假设元件。")
                if self.editor.doc.spec["backend"] == "reference"
                else tr("有效结能量需由工艺或实测标定。")
            ),
        )
        bind(self.summary, "setText", tr("岛宽搜索范围  ±25%    ·    栅格  1 nm"))
        if hasattr(self, "message"):
            self.status(tr("等待计算当前输入"))

    def settings(self):
        return {**{k: box.value() for k, box in self.inputs.items()}, "cap_source": self.cap_source}

    def export_task(self):
        path, _ = QFileDialog.getSaveFileName(
            self, tr("保存智能体任务"), str(Path.home() / "width-task.json"), "JSON (*.json)"
        )
        if not path:
            return
        try:
            template = proposal_template(self.target, self.settings())
            if self.report:
                template["observations"] = [
                    {
                        "width_um": t["parameters"]["width"],
                        "f01_ghz": t["metrics"]["spectrum.f01"]["value"],
                    }
                    for t in self.report["run"]["history"]
                ]
            Path(path).write_text(json.dumps(template, indent=2, allow_nan=False), encoding="utf8")
            self.status(
                tr("请智能体填写 proposals 并保留 context_id，然后选择智能体提案文件进行评估。")
            )
        except (ValueError, OSError) as exc:
            self.status(str(exc), True)

    def optimize(self):
        strategy = self.method.currentData()
        extra = {"strategy": strategy, "trials": self.trials.value()}
        if strategy == "agent":
            path, _ = QFileDialog.getOpenFileName(
                self, tr("导入智能体提案"), str(Path.home()), "JSON (*.json)"
            )
            if not path:
                return
            try:
                if Path(path).stat().st_size > 1024 * 1024:
                    raise ValueError(tr("提案文件须小于 1 MiB"))
                extra["packet"] = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            except (ValueError, OSError, RecursionError) as exc:
                self.status(str(exc), True)
                return
        elif strategy == "chat":
            model = self.model.text().strip()
            if not model:
                self.status(tr("请填写模型名，并在 PYTHONPATH 配置原 QSteer 客户端"), True)
                return
            if (
                QMessageBox.question(
                    self,
                    tr("使用已配置的模型"),
                    tr(
                        "将通过本机 QSteer 客户端发送目标、变量范围和候选指标。模型服务可能计费。继续运行？"
                    ),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
            extra["model"] = model
        self.run("tune", **extra)

    def show_screen(self, result):
        self.report = result
        if "comparison" in result:
            delta = result["comparison"]
            bind(
                self.compare_text,
                "setText",
                tr(
                    "采纳前 {} GHz     ·     预测 {} GHz     ·     当前 {} GHz     ·     相对预测 {} MHz",
                    f"{delta['initial_ghz']:.6f}",
                    f"{delta['prediction_ghz']:.6f}",
                    f"{delta['current_ghz']:.6f}",
                    f"{delta['shift_mhz']:+.3f}",
                ),
            )
            self.compare_text.show()
        run = result["run"]
        best = run["best"]["iteration"]
        loss = result["coherence"]["outputs"]
        values = [
            result["spectrum"]["outputs"]["f01"]["value"],
            result["spectrum"]["outputs"]["anharmonicity"]["value"] * 1000,
            loss["T1"]["value"] * 1e6,
            loss["T2"]["value"] * 1e6,
        ]
        for i, value in enumerate(values):
            bind(self.numbers[i], "setText", f"{value:.{6 if i==0 else 3}f}")
        self.plot.goal = self.inputs["goal"].value()
        self.plot.tol = self.inputs["tol_mhz"].value() / 1000
        for t in run["history"]:
            i = t["iteration"]
            f = t["metrics"]["spectrum.f01"]["value"]
            error = f - self.plot.goal
            self.plot.points.append(f)
            gate = t["decision"].get("decisions", {}).get("width", {}).get("gate")
            verdict = (
                tr("原版")
                if not i
                else tr("最优") if i == best else tr("达标") if t["score"] <= 1 else tr("未达标")
            )
            if not i and len(run["history"]) == 1:
                verdict = tr("当前")
            if gate in ("bound_reject", "invalid"):
                verdict = tr("提案拒绝")
            _row(
                self.trials_table,
                (
                    f"{i:02d}",
                    f"{t['parameters']['width']:.3f}",
                    f"{t['cap_ff']:.4f}",
                    f"{f:.6f}",
                    f"{error*1000:+.3f}",
                    f"{abs(error)/self.plot.goal:.3%}",
                    verdict,
                ),
                TEAL if i == best else BLUE if not i else TEXT,
            )
        count = len(run["history"])
        result_text = tr("达到目标") if run["status"] == "target_met" else tr("未达目标")
        bind(
            self.summary,
            "setText",
            (
                tr("{} 次评估    ·    {}    ·    最优 #{}", count, result_text, f"{best:02d}")
                if count > 1
                else tr("当前设计    ·    {}", result_text)
            ),
        )
        self.trials_table.selectRow(best)
        self.plot.update()

    def choose(self, index, *_):
        self.validated = None
        self.adopt.setEnabled(False)
        self.shape.preview()
        if not self.report or index < 0:
            return
        self.plot.selected = index
        self.plot.update()
        t = self.report["run"]["history"][index]
        decision = t["decision"]
        width = t["parameters"]["width"]
        initial = self.target["dimensions_um"]["island_width"]
        self.check.setEnabled(self.can_check())
        if index == 0:
            text = tr("原版几何与输入假设。请检查基准总电容、有效结能量和损耗参数的来源。")
        else:
            proposal = decision.get("proposal", {})
            reason = proposal.get("rationale") or (
                tr("坐标搜索")
                if decision["strategy"] == "coordinate_search"
                else tr("查看任务证据中的提案与门控记录")
            )
            gate = decision.get("decisions", {}).get("width", {}).get("gate", "")
            gate = {
                "step_limited": tr("单步限幅"),
                "accepted": tr("已评估"),
                "bound_reject": tr("越界，沿用原值"),
            }.get(gate, gate)
            if reason == LOCAL_RATIONALE:
                reason = tr(reason)
            text = (
                f"ΔW {width-initial:+.3f} µm    "
                + gate
                + "    "
                + (reason if isinstance(reason, str) else str(reason))
            )
        bind(self.reason, "setText", text[:165])
        bind(self.reason, "setToolTip", text)

    def can_check(self):
        index = self.trials_table.currentRow()
        if self.editor.job or not self.report or index <= 0:
            return False
        row = self.report["run"]["history"][index]
        gate = row["decision"].get("decisions", {}).get("width", {}).get("gate")
        return (
            gate not in ("bound_reject", "invalid")
            and row["parameters"]["width"] != self.target["dimensions_um"]["island_width"]
        )

    def validate(self):
        if not self.report or not self.check.isEnabled():
            return
        trial = self.report["run"]["history"][self.trials_table.currentRow()]
        self.run(
            "validate",
            width=trial["parameters"]["width"],
            source=self.source_id,
            iteration=trial["iteration"],
        )

    def accept_width(self):
        if not self.validated or self.editor.job or self.editor.study is not self:
            return
        from edaq.interfaces.analysis import content_revision

        from ._study_tasks import candidate

        result, preview = self.validated
        doc = self.editor.doc
        try:
            project = candidate(doc.project, self.target, result["width"])
            if (
                content_revision(project.document) != result["project"]
                or preview["layout_revision"] != result["layout"]
            ):
                raise ValueError(tr("检查版本与候选不一致"))
            if not doc._commit(project.document):
                return
        except (ValueError, KeyError, TypeError) as exc:
            self.status(str(exc), True)
            return
        if self.report:
            trial = self.report["run"]["history"][self.trials_table.currentRow()]
            settings = self.settings()
            # Never carry the original EM value over as an extraction for a different geometry.
            if trial["cap_ff"] <= self.inputs["cap_ff"].maximum():
                self.editor.calibrations[(result["layout"], self.name)] = {
                    **settings,
                    "cap_ff": trial["cap_ff"],
                    "cap_source": {"estimated_from": self.source_id},
                    "comparison": {
                        "source": self.source_id,
                        "initial_ghz": self.report["run"]["history"][0]["metrics"]["spectrum.f01"][
                            "value"
                        ],
                        "prediction_ghz": trial["metrics"]["spectrum.f01"]["value"],
                        **{k: settings[k] for k in ("ej_ghz", "charge", "fixed_ff")},
                    },
                    "em": next(
                        (
                            record["task"]["em"]
                            for _, record in reversed(self.records)
                            if record.get("result", {}).get("em", {}).get("request_id")
                            and record["result"]["em"]["request_id"] == self.cap_source
                        ),
                        None,
                    ),
                }
        self.editor.refresh(preview, reset=True)
        self.ui.mode("layout")
        self.ui.locate(self.name)
        self.ui.message(
            tr(
                "已采纳 {} 岛宽 {} µm   ·   Ctrl+Z 撤销   ·   F6 重新验证掩膜",
                self.name,
                f"{result['width']:g}",
            )
        )

    def _electromagnetic(self):
        page, v, r = _split()
        self.em_controls = page.findChild(QScrollArea)
        v.addWidget(label(tr("局部静电电容矩阵"), TEAL, 14, False, True))
        v.addWidget(
            _note(
                tr(
                    "从当前器件提取基础金属和地平面挖空，保留基片厚度。忽略相邻器件、结区、另一片和封装。"
                )
            )
        )
        self.backend = QComboBox()
        for title, k in (("Palace", "palace"), ("Ansys  /  Q3D", "ansys"), ("COMSOL", "comsol")):
            add_option(self.backend, title, k)
        v.addWidget(self.backend)
        self.em_inputs = _form(
            v,
            (
                ("permittivity", tr("相对介电常数"), 11.45, "", 1, 1000, 3, 0.1),
                ("mesh_um", tr("最大网格"), 80, "µm", 1, 5000, 2, 5),
                ("margin_um", tr("边界留量"), 250, "µm", 1, 10000, 2, 10),
            ),
        )
        v.addWidget(
            _note(tr("边界留量同时用于局部基片扩展和空气域。求解前请核对材料、边界和网格收敛性。"))
        )
        v.addWidget(line())
        v.addWidget(_button("check", tr("预检并保存请求"), lambda: self.run("prepare")))
        self.mesh = _button("layers", tr("生成 Palace 网格"), lambda: self.run("mesh"))
        v.addWidget(self.mesh)
        v.addWidget(_button("run", tr("提交原生求解"), lambda: self.run("solve"), True))
        v.addWidget(
            _note(
                tr("提交会启动本机求解器，可能使用许可证。外部程序运行时取消将等待其退出。"), AMBER
            )
        )
        v.addStretch()
        row, h = pane(False, 12)
        self.em_shape = IslandView(self.item)
        h.addWidget(self.em_shape, 5)
        info, iv = pane(True, 9, (13, 16, 14, 16), "band")
        iv.addWidget(label(tr("局部模型"), TEAL, 14, False, True))
        self.em_info = _note("", TEXT)
        iv.addWidget(self.em_info, 1)
        h.addWidget(info, 5)
        r.addWidget(row, 4)
        r.addWidget(label(tr("Maxwell 电容矩阵"), TEXT, 14, False, True))
        self.matrix = _table((tr("系数"), tr("数值 / fF"), tr("状态")))
        r.addWidget(self.matrix, 4)
        self.em_note = _note("")
        r.addWidget(self.em_note)
        self.transfer = _button("arrow", tr("将差模电容用于电路"), self.transfer_cap)
        r.addWidget(self.transfer)
        for box in self.em_inputs.values():
            box.valueChanged.connect(self.reset_em)
        self.backend.currentIndexChanged.connect(self.reset_em)
        self.reset_em()
        return page

    def reset_em(self):
        self.em = None
        self.mesh.setVisible(self.backend.currentData() == "palace")
        self.matrix.setRowCount(0)
        self.transfer.setEnabled(False)
        bind(
            self.em_info,
            "setText",
            tr("所选器件   ")
            + self.name
            + "\n\n"
            + "\n".join(f"{k}    {v:g} µm" for k, v in self.item["attrs"].items()),
        )
        bind(self.em_note, "setText", tr("等待预检或求解。预检和生成网格均不会启动原生求解器。"))

    def show_em(self, em):
        self.em = em
        w, h = em["size_um"]
        count = len(em["conductors"])
        adapter = tr("已检出") if em["adapter_installed"] else tr("未检出")
        state = {
            "prepared": tr("预检完成，未求解"),
            "meshed": tr("网格已生成，未求解"),
            "solved": tr("已返回矩阵"),
        }[em["status"]]
        bind(
            self.em_info,
            "setText",
            tr(
                "{}    ·    {}\n\n基片    {} × {} µm\n浮置电极    {}    /    接地    {}\nPython 依赖    {}\n请求    {}",
                em["backend"],
                state,
                f"{w:.1f}",
                f"{h:.1f}",
                count,
                len(em["grounds"]),
                adapter,
                em["request_id"][:16],
            ),
        )
        for key, value in em.get("matrix_ff", {}).items():
            _row(self.matrix, (key, f"{value:.6f}", tr("已求解")), TEAL)
        if "differential_ff" in em:
            bind(
                self.em_note,
                "setText",
                tr(
                    "两岛差模电容为 {} fF。转入电路时再加上已设定的固定部分。",
                    f"{em['differential_ff']:.5f}",
                ),
            )
            self.transfer.setEnabled(True)
        else:
            bind(self.em_note, "setText", state + tr("。只有双浮岛量子比特的有效矩阵可转入电路。"))

    def transfer_cap(self):
        if self.em is None or "differential_ff" not in self.em:
            return
        box = self.inputs["cap_ff"]
        value = self.em["differential_ff"] + self.inputs["fixed_ff"].value()
        if not box.minimum() <= value <= box.maximum():
            self.status(tr("总电容超出电路输入范围，请检查矩阵"), True)
            return
        self.reset_screen()
        box.setValue(value)
        self.cap_source = self.em["request_id"]
        bind(
            self.origin,
            "setText",
            tr(
                "差模电容来自 {} · {}，另加固定部分。仅适用局部模型。",
                self.em["backend"],
                self.cap_source[:12],
            ),
        )
        self.tab(0)

    def _records(self):
        page, v = pane(True, 10, (14, 12, 14, 12))
        self.log = _table((tr("本次会话"), tr("任务"), tr("状态"), tr("用时"), tr("任务目录")))
        self.log.currentCellChanged.connect(self.record_selected)
        v.addWidget(self.log, 2)
        row, h = pane(False, 7)
        h.addWidget(label(tr("输入、建议与验证证据"), TEAL, 13, False, True))
        h.addStretch()
        h.addWidget(
            tool(
                "home",
                tr("打开所选目录"),
                tr("查看原始文件"),
                lambda: self.open_folder(self.log.currentRow()),
            )
        )
        v.addWidget(row)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(font(12, True))
        style_widget(self.details, "background:#0e1621;border:0;padding:10px;")
        bind(
            self.details,
            "setPlaceholderText",
            tr("任务完成后可在这里核对原始输入、模型决策、验证检查和错误。"),
        )
        v.addWidget(self.details, 5)
        return page

    def record_selected(self, index, *_):
        if 0 <= index < len(self.records):
            self.details.setPlainText(
                json.dumps(self.records[index][1], ensure_ascii=False, indent=2)
            )

    def open_folder(self, index=-1):
        if isinstance(index, bool):
            index = -1
        if self.records:
            directory = self.records[index][0]
            if directory.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
            else:
                self.status(tr("此任务未产生文件或目录已移除"), True)

    def run(self, kind, **extra):
        if self.editor.job or self.editor.study is not self:
            return
        request = {"kind": kind, "subject": self.target, **extra}
        if kind in ("tune", "circuit", "verify"):
            self.reset_screen()
            request["settings"] = self.settings()
            if (
                self.comparison
                and kind != "tune"
                and all(
                    request["settings"][k] == self.comparison[k]
                    for k in ("ej_ghz", "charge", "fixed_ff")
                )
            ):
                request["comparison"] = self.comparison
        elif kind == "validate":
            self.choose(self.trials_table.currentRow())
        else:
            self.reset_em()
            request["em"] = {
                "backend": self.backend.currentData(),
                **{k: box.value() for k, box in self.em_inputs.items()},
            }
        self.editor.start_job(study=request)
        if self.editor.job:
            self.started = time.monotonic()
            self.timer.start(300)
            self.tick()

    def tick(self):
        job = self.editor.job
        if not job or not job.study:
            self.timer.stop()
            return
        state = tr("已请求取消，等待任务退出") if job.cancelled else tr("正在执行")
        self.status(
            state
            + "    ·    "
            + TASKS[job.study["kind"]]
            + f"    ·    {time.monotonic()-self.started:.1f} s"
        )

    def busy(self, on):
        self.controls.setEnabled(not on)
        self.em_controls.setEnabled(not on)
        self.trials_table.setEnabled(not on)
        self.plot.setEnabled(not on)
        self.transfer.setEnabled(not on and self.em is not None and "differential_ff" in self.em)
        self.stop.setVisible(on and bool(self.editor.job and self.editor.job.study))
        self.check.setEnabled(not on and self.can_check())
        self.adopt.setEnabled(not on and self.validated is not None)

    def completed(self, job, payload):
        self.timer.stop()
        task = job.study
        kind = task["kind"]
        error = payload.get("error")
        failed = bool(error or payload.get("cancelled"))
        state = tr("已完成")
        summary = TASKS[kind] + "  ·  " + tr("已完成")
        record = payload.get("study", {"task": task, **payload})
        if failed:
            state = tr("已取消") if payload.get("cancelled") else tr("执行失败")
            summary = state + "  ·  " + (error or tr("未修改工程"))
            if kind in ("prepare", "mesh", "solve"):
                bind(self.em_note, "setText", summary[:170])
        else:
            result = record["result"]
            if kind == "validate":
                self.validated = (result, payload["preview"])
                self.shape.preview(payload["preview"]["items"][self.name])
                self.adopt.setEnabled(True)
                summary = tr(
                    "候选宽度 {} µm    ·    {} 项整片几何检查通过，未执行 DRC 或场求解",
                    f"{result['width']:.3f}",
                    len(result["checks"]),
                )
                bind(self.reason, "setText", summary)
                bind(self.reason, "setToolTip", summary)
            elif "run" in result:
                self.source_id = job.study_folder.name
                self.show_screen(result)
                if kind == "verify":
                    verify = result["verifier"]
                    failed = not verify["passed"]
                    state = tr("复核通过") if not failed else tr("复核未通过")
                    plan = verify["plan"]
                    summary = tr("{}   ·   历史 {} 次   ·   ", state, plan["history_size"]) + (
                        "、".join(verify["findings"]) or tr("全部检查通过")
                    )
                    if verify.get("storage_error"):
                        summary += tr("  ·  经验未保存")
                    bind(self.reason, "setText", summary + tr("   ·   详见任务与证据"))
                    bind(self.reason, "setToolTip", summary)
                    record = {
                        tr("复核结论"): state,
                        tr("未通过项"): verify["findings"],
                        tr("历史建议"): plan["suggestion"],
                        tr("检查顺序"): plan["check_order"],
                        tr("检查结果"): verify["checks"],
                        **record,
                    }
                elif kind == "tune":
                    state = (
                        tr("达到目标")
                        if result["run"]["status"] == "target_met"
                        else tr("未达目标")
                    )
                    summary = (
                        tr("电路筛选") + state + tr("   ·   选择一行并检查候选，可对比真实金属轮廓")
                    )
            else:
                self.show_em(result["em"])
                if kind != "solve":
                    state = tr("未求解")
                    summary += tr("   ·   未执行场求解")
        self.records.append((job.study_folder, record))
        elapsed = time.monotonic() - self.started
        _row(
            self.log,
            (len(self.records), TASKS[kind], state, f"{elapsed:.1f} s", job.study_folder.name),
            AMBER if failed else TEAL,
        )
        self.log.selectRow(len(self.records) - 1)
        self.folder.setEnabled(True)
        self.status(summary, failed)
        self.ui.message(summary[:80], failed)
