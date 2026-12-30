"""Native, read-only reference study. Nothing here mutates the active layout project."""

from collections import Counter
from functools import partial

from PySide6.QtCore import QObject, QPointF, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGraphicsScene,
    QGraphicsView,
    QVBoxLayout,
)

from . import _q36
from ._canvas import pen
from ._colors import ink
from ._i18n import bind, tr
from ._study_plots import AMBER, BLUE, PAPER
from ._study_view import _button, _note
from ._theme import DIM, ROLES, TEAL, TEXT, font, label, line, pane, tool


class _Result(QObject):
    ready = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.result = _Result()

    def run(self):
        try:
            result = self.fn()
        except Exception as exc:
            result = exc
        self.result.ready.emit(result)


class _Drawing(QGraphicsView):
    selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMinimumSize(450, 350)

    def fit(self):
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.fit()

    def wheelEvent(self, event):  # noqa: N802
        factor = 1.18 ** (event.angleDelta().y() / 120)
        if 0.12 < self.transform().m11() * factor < 24:
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event):  # noqa: N802
        item = self.itemAt(event.position().toPoint())
        if item and item.data(0) and event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(item.data(0))
            event.accept()
            return
        super().mousePressEvent(event)

    def reset(self):
        self.scene().clear()
        self.setBackgroundBrush(ink(PAPER))
        self.setSceneRect(-394, -310, 788, 620)
        self.fit()

    def text(self, x, y, s, size=16, color=TEXT, bold=False):
        item = self.scene().addSimpleText(str(s), font(size, bold=bold))
        item.setBrush(ink(color))
        item.setPos(QPointF(x, y) - item.boundingRect().center())
        return item

    def graph(self, d, name):
        positions = {
            n: QPointF(x * 100 / d["parameters"]["pitch"], -y * 100 / d["parameters"]["pitch"])
            for n, (x, y) in d["qubits"].items()
        }
        neighbors = set()
        for a, b in d["edges"]:
            active = name in (a, b)
            if active:
                neighbors.update((a, b))
            color = AMBER if active else "#57728b"
            start, end = positions[a], positions[b]
            self.scene().addLine(
                start.x(), start.y(), end.x(), end.y(), pen(color, 3 if active else 1.5)
            )
            x, y = ((start + end) / 2).toTuple()
            self.scene().addPolygon(
                QPolygonF([QPointF(x + u, y + v) for u, v in ((0, -6), (6, 0), (0, 6), (-6, 0))]),
                pen(color),
                ink(color),
            )
        for n, pt in positions.items():
            x, y = pt.toTuple()
            color = AMBER if n == name else TEAL if n in neighbors else BLUE
            circle = self.scene().addEllipse(
                x - 28,
                y - 28,
                56,
                56,
                pen(color, 2),
                ink("#183d40" if n in neighbors else "#1d2935"),
            )
            for item in (circle, self.text(x, y, n, 16, color, True)):
                item.setData(0, n)
                item.setCursor(Qt.CursorShape.PointingHandCursor)

    def routes(self, paths, name):
        self.scene().addRect(-300, -300, 600, 600, pen(DIM), ink("#111d2a"))
        for role, target, path in sorted(paths, key=lambda r: r[1] == name):
            item = self.scene().addPath(path, pen(ROLES[role][1], 2.8 if target == name else 1.1))
            item.setOpacity(1 if target == name else 0.76)
            item.setToolTip(f"{ROLES[role][0]}   {target}")

    def levels(self, f, alpha):
        for i, y in enumerate([210, 0, -200]):
            self.scene().addLine(-260, y, 265, y, pen([TEAL, BLUE, "#bc9afa"][i], 3))
            self.text(-305, y, f"|{i}⟩", 24)
            if i:
                self.scene().addLine(-150, y + 12, -150, y + 182, pen(DIM))
                self.text(45, y + 100, f"{f+(i-1)*alpha/1000:.6f} GHz", 29, TEAL, True)

    def curve(self, values, point):
        low, high = values[-1], values[0]

        def xy(phi, f):
            return QPointF(-283 + 1180 * phi, 228 - 448 * (f - low) / (high - low))

        for i in range(6):
            value = low + (high - low) * i / 5
            x, y = xy(i / 10, value).toTuple()
            self.scene().addLine(-283, y, 307, y, pen("#303946"))
            self.scene().addLine(x, -220, x, 228, pen("#303946"))
            self.text(-330, y, f"{value:.2f}", 15, DIM)
            self.text(x, 255, f"{i/10:.1f}", 15, DIM)
        self.text(-330, -255, "GHz", 16)
        self.text(12, 288, "Φ / Φ₀", 16)
        path = QPainterPath(xy(0, high))
        for i, f in enumerate(values):
            path.lineTo(xy(i / 100, f))
        self.scene().addPath(path, pen(TEAL, 3))
        if point:
            x, y = xy(*point).toTuple()
            self.scene().addLine(-283, y, 307, y, pen(AMBER, 1.5, Qt.PenStyle.DashLine))
            self.scene().addEllipse(x - 7, y - 7, 14, 14, pen(TEXT), ink(TEAL))
            self.text(x, y - 31, f"{point[0]:.5f} Φ₀", 18, TEAL, True)

    def readouts(self, d, name, rows):
        for key, (x, y) in d["qubits"].items():
            x, y = x * 120 / d["parameters"]["pitch"], -y * 88 / d["parameters"]["pitch"]
            edge = AMBER if key == name else "#303946"
            color = AMBER if key == name else TEAL
            box = self.scene().addRect(
                x - 55, y - 39, 110, 78, pen(edge, 2), ink("#183d40" if key == name else "#1d2935")
            )
            freq = rows[key]["loaded_readout_GHz"]
            for item in (
                box,
                self.text(x, y - 15, key, 15, DIM),
                self.text(x, y + 12, f"{freq:.4f}", 19, color, True),
            ):
                item.setData(0, key)
                item.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text(0, 285, tr("加载读出频率   /   GHz"), 16, DIM)

    def matrix(self, m):
        for i, key in enumerate(m["terminals"]):
            self.text(-312, i * 106 - 130, key, 18, TEAL, True)
            self.text(i * 146 - 187, -219, key, 18, TEAL, True)
            for j, v in enumerate(m["matrix_fF"][i]):
                x, y = j * 146 - 187, i * 106 - 130
                self.scene().addRect(
                    x - 70, y - 50, 140, 100, pen(PAPER), ink("#183d40" if i == j else "#1d2935")
                )
                self.text(x, y, f"{v:.4f}", 19, TEAL if i == j else TEXT, True)
        self.text(35, 269, "Maxwell    /    fF", 18, DIM)


class ReferenceStudy(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.editor_window = window
        self.data = None
        self.screen_report = None
        self.paths = []
        self.point = None
        self.curves = {}
        self.page = 0
        self.task = None
        self.resize(1190, 760)
        bind(self, "setWindowTitle", tr("Q36 设计评审"))
        layout = QVBoxLayout(self)
        header, h = pane(False, 14, (12, 7, 12, 7), "header")
        h.addWidget(label("EDA-Q    /    Flip-Chip V1", TEAL, 17, False, True))
        h.addWidget(label(tr("Q36 参考版"), TEXT, 16, False, True))
        h.addStretch()
        h.addWidget(_button("layers", tr("三维结构"), self.structure))
        layout.addWidget(header)
        self.bar, h = pane(False, 2, name="bar")
        self.tabs = []
        for index, title in enumerate(
            (
                tr("逻辑拓扑"),
                tr("等效电路"),
                tr("工作点调优"),
                tr("电磁提取"),
                tr("物理版图"),
                tr("工艺初筛"),
                tr("版图导出"),
            )
        ):
            b = tool("", title, title, lambda _, i=index: self.show_page(i), True)
            b.setObjectName("tab")
            b.setFixedHeight(38)
            h.addWidget(b, 1)
            self.tabs.append(b)
        layout.addWidget(self.bar)
        mid, h = pane(False, 8)
        self.view = _Drawing()
        h.addWidget(self.view, 1)
        self.side, v = pane(True, 11, (17, 19, 17, 19), "band")
        self.side.setFixedWidth(326)
        h.addWidget(self.side)
        v.addWidget(label(tr("量子比特"), DIM))
        self.qubit = QComboBox()
        v.addWidget(self.qubit)
        self.heading = label("", TEAL, 19, False, True)
        v.addWidget(self.heading)
        v.addWidget(line())
        self.details = label("", TEXT, 14)
        self.details.setWordWrap(True)
        v.addWidget(self.details)
        self.target = QDoubleSpinBox()
        self.target.setDecimals(5)
        self.target.setRange(0.001, 15)
        self.target.setValue(4.55)
        self.target.setSuffix(" GHz")
        self.target.setSingleStep(0.05)
        v.addWidget(self.target)
        self.order = QComboBox()
        self.target.hide()
        self.order.hide()
        self.order.addItems(["Palace   /   P2", "Palace   /   P3"])
        self.order.addItems(list(_q36.VARIANTS))
        v.addWidget(self.order)
        self.result_label = label("", TEAL, 16, False, True)
        self.result_label.setWordWrap(True)
        v.addWidget(self.result_label)
        v.addStretch()
        self.info = _note("")
        v.addWidget(self.info)
        self.run = _button("run", tr("计算当前"), self.execute, True)
        v.addWidget(self.run)
        layout.addWidget(mid, 1)
        self.status = label("", DIM, 12)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.view.selected.connect(self.qubit.setCurrentText)
        self.qubit.currentIndexChanged.connect(self.reset_point)
        self.target.valueChanged.connect(self.reset_point)
        self.order.currentIndexChanged.connect(self.refresh)
        self.start(_q36.load_reference, "load")

    def structure(self):
        self.hide()
        self.editor_window.open_delivery_structure("")

    def start(self, fn, kind):
        self.busy(kind)
        self.task = _Task(fn)
        self.task.result.ready.connect(self.task_finished)
        QThreadPool.globalInstance().start(self.task)

    def busy(self, kind):
        self.kind = kind
        self.bar.setEnabled(not kind)
        self.side.setEnabled(not kind)
        bind(
            self.status,
            "setText",
            (
                tr("正在处理参考版…")
                if kind
                else tr("只读参考版。调优结果不会改写当前工程或归档掩膜。")
            ),
        )

    @Slot(object)
    def task_finished(self, result):
        kind = self.kind
        self.busy("")
        self.task = None
        if isinstance(result, Exception):
            bind(self.status, "setText", str(result))
            if not self.data:
                self.side.setEnabled(True)
                self.qubit.setEnabled(False)
                bind(self.run, "setText", tr("重新加载"))
                self.bar.setEnabled(False)
            return
        if kind == "load":
            self.data = result
            scale = 600 / result["parameters"]["carrier_die"]
            for n in result["nets"]:
                path = QPainterPath()
                path.addPolygon(
                    QPolygonF([QPointF(scale * x, -scale * y) for x, y in n["centerline_um"]])
                )
                self.paths.append((n["role"], n["target"], path))
            self.qubit.addItems(sorted(result["qubits"]))
            self.qubit.setCurrentText("Q14")
            self.show_page(0)
        elif kind == "drc":
            self.screen_report = result
            self.refresh()
        else:
            bind(self.status, "setText", tr("已导出参考掩膜至 {}", result))

    def reset_point(self):
        self.point = None
        self.refresh()

    def show_page(self, i):
        self.page = i
        self.busy("")
        self.refresh()

    def refresh(self):
        if not self.data or self.kind:
            return
        i = self.page
        d = self.data
        for j, b in enumerate(self.tabs):
            b.setChecked(i == j)
        self.order.setVisible(i == 3)
        self.target.setVisible(i == 2)
        self.qubit.setEnabled(i < 5)
        name = self.qubit.currentText()
        row = d["estimates"][name]
        rep = row["representative"]
        ref = d["review"]
        params = d["parameters"]
        self.view.reset()
        metric = ""
        if i == 0:
            self.view.graph(d, name)
            neighbors = [b if a == name else a for a, b in d["edges"] if name in (a, b)]
            title = tr("阵列与近邻")
            details = tr(
                "{} 个量子比特   /   {} 个耦合器\n\n{} 个信号端口\n\n名义片间距    {} µm",
                len(d["qubits"]),
                len(d["edges"]),
                ref["signal_pads"],
                params["chip_gap"],
            )
            metric = "   ·   ".join(neighbors)
            note = tr("单击拓扑节点选择器件。橙色连线标出该比特的近邻。")
            action = tr("计算能谱")
        elif i == 1:
            f, a = _q36.evaluate(d, name, 0)
            self.view.levels(f, a)
            title = tr("零磁通能谱")
            details = f"CΣ    {float(row['Ceff_fF']):.5f} fF\n\nEJ / h    {d['junctions'][name]['zero_flux_total_EJ_over_h_GHz']} GHz"
            metric = f"f₀₁    {f:.6f} GHz\n\nα    {a:.3f} MHz"
            note = tr("总电容来自代表器件 {} 的分组估算。计算采用对称双结单模模型。", rep)
            action = tr("工作点调优")
        elif i == 2:
            if name not in self.curves:
                self.curves[name] = [_q36.evaluate(d, name, j / 100)[0] for j in range(51)]
            self.view.curve(self.curves[name], self.point)
            title = tr("磁通调谐曲线")
            details = tr("目标跃迁频率")
            if self.point:
                metric = f"Φ / Φ₀    {self.point[0]:.6f}\n\nf₀₁    {self.point[1]:.6f} GHz"
            note = tr("在 0 至 0.5 Φ₀ 内搜索。仅改变模型偏置，几何尺寸保持不变。")
            action = tr("搜索工作点")
        elif i == 3 and self.order.currentIndex() >= 2:
            rows = d["readouts"][self.order.currentIndex() - 2]
            reading = rows[name]
            self.view.readouts(d, name, rows)
            title = tr("读出通道对比")
            details = tr(
                "片间距    {} µm\n\n读出腔长    {} µm",
                params["chip_gap"],
                f"{reading['res_length_um']:.2f}",
            )
            metric = (
                f"g / 2π    {reading['g_over_2pi_MHz']:.3f} MHz\n\n"
                f"κ / 2π    {reading['kappa_over_2pi_MHz']:.4f} MHz"
            )
            note = tr("四版补充模型的名义结果。选择节点查看参数，切换方案不会更换归档掩膜。")
            action = tr("物理版图")
        elif i == 3:
            m = d["matrices"][rep, self.order.currentIndex() + 2]
            self.view.matrix(m)
            title = tr("局部电容矩阵")
            details = tr(
                "代表器件    {}\n\n未收敛的误差估计    {} 项",
                rep,
                m["estimator_nonconvergence_count"],
            )
            metric = tr("主方程已收敛") if m["primal_solve_converged"] else tr("主方程未收敛")
            note = tr("回读归档的 Palace 场解。切换有限元阶次可对比矩阵，不会启动新求解。")
            action = tr("物理版图")
        else:
            self.view.routes(self.paths, name)
            if i == 4:
                title = tr("装配走线")
                counts = Counter(r["role"] for r in d["nets"])
                details = "\n\n".join(f"{ROLES[k][0]}     {n}" for k, n in counts.items())
                metric = tr("{} 个网络    /    {} 对铟柱", len(d["nets"]), ref["bump_pairs"])
                note = tr("按归档中心线绘制。滚轮缩放，拖动平移，切换比特高亮关联线路。")
                action = tr("适应视图")
            elif i == 5:
                title = tr("单片工程初筛")
                report = (
                    self.screen_report
                    if self.screen_report is not None
                    else {"carrier": ref["carrier_screening_markers"]}
                )
                details = "\n\n".join(
                    f"{die}   /   {key}    {n}"
                    for die, counts in report.items()
                    for key, n in counts.items()
                ) or tr("未检出标记")
                metric = (
                    tr("本次双片初筛") if self.screen_report is not None else tr("载片归档结果")
                )
                note = tr("重新检查需本机 KLayout。工程初筛不能作为加工放行依据。")
                action = tr("重新检查双片")
            else:
                title = tr("导出参考掩膜")
                details = tr("量子芯片、载片与装配图\n\nGDS    /    OASIS")
                metric = tr("工程评审版")
                note = tr("解包六份原始版图、配色、网表与工艺请求。保留原有初筛标记。")
                action = tr("选择导出目录")
        for obj, value in (
            (self.heading, title),
            (self.details, details),
            (self.result_label, metric),
            (self.info, note),
            (self.run, action),
        ):
            bind(obj, "setText", value)
        for setter in ("setToolTip", "setAccessibleName"):
            bind(self.run, setter, action)

    def execute(self):
        if self.task is not None:
            return
        if not self.data:
            self.start(_q36.load_reference, "load")
            return
        if self.page == 2:
            self.point = _q36.working_point(
                self.data, self.qubit.currentText(), self.target.value()
            )
            self.refresh()
            if not self.point:
                bind(self.result_label, "setText", tr("目标超出调谐范围"))
        elif self.page == 4:
            self.view.fit()
        elif self.page == 5:
            editor = self.editor_window.editor
            if editor.klayout or editor.choose_klayout():
                self.start(partial(_q36.screen_reference, editor.klayout), "drc")
        elif self.page == 6:
            parent = QFileDialog.getExistingDirectory(self, tr("选择导出目录"))
            if parent:
                self.start(partial(_q36.export_reference, parent), "export")
        else:
            self.show_page(self.page + 1)
