"""Short transactional forms. Rejecting a dialog never mutates a project."""

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
)

from edaq.layout.placement import place_topology

from ._document import MODELS, Document, graph_of, make_project, model_choices
from ._i18n import tr


class Form(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(400)
        self.form = QFormLayout(self)
        self.form.setSpacing(12)
        self.form.setContentsMargins(20, 20, 20, 18)
        self.fields = {}

    def field(self, title, widget):
        self.fields[title] = widget
        self.form.addRow(title, widget)
        return widget

    def number(self, title, value, unit="", minimum=-1e7, step=1):
        box = QDoubleSpinBox()
        box.setDecimals(6 if unit == "mm" else 3)
        box.setRange(minimum, 1e7)
        box.setValue(value)
        box.setSuffix(" " + unit)
        box.setSingleStep(step)
        return self.field(title, box)

    def note(self, text):
        hint = QLabel(text)
        hint.setWordWrap(True)
        from ._colors import style_widget

        style_widget(hint, "color:#9eb2c6")
        self.form.addRow(hint)

    def submit(self, action):
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("确定"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("取消"))
        self.form.addRow(buttons)
        buttons.rejected.connect(self.reject)

        def commit():
            try:
                self.value = action()
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                QMessageBox.warning(self, tr("输入无效"), str(exc))
                return
            self.accept()

        buttons.accepted.connect(commit)
        if self.exec() == QDialog.DialogCode.Accepted:
            return self.value
        return None


def new_project(parent):
    f = Form(parent, tr("新建 EDA-Q 工程"))
    name = f.field(tr("工程名"), QLineEdit("Grid"))
    name.selectAll()
    f.note(tr("工程名可用英文字母、数字、下划线和短横线。"))
    rows = f.field(tr("行"), QSpinBox())
    columns = f.field(tr("列"), QSpinBox())
    for box in (rows, columns):
        box.setRange(1, 32)
        box.setValue(3)
    connected = f.field(tr("拓扑"), QCheckBox(tr("生成横向与纵向近邻连接")))
    connected.setChecked(True)
    pdk = f.field(tr("工艺与默认模型"), QComboBox())
    for backend, title in (("reference", tr("参考 PDK")), ("qfoundry", "QFoundry")):
        pdk.addItem(f"{title}  ·  {MODELS[backend]}", backend)
    pitch = f.number(tr("网格节距"), 3, "mm", 0.000001, 0.1)
    f.note(tr("1 行 1 列可从单节点开始。参考器件没有约瑟夫森结。QFoundry 需要本机原生 PDK。"))
    return f.submit(
        lambda: Document(
            make_project(
                name.text().strip(),
                rows.value(),
                columns.value(),
                pdk.currentData(),
                pitch.value() / 1000,
                connected.isChecked(),
            )
        )
    )


def project_options(parent, doc):
    f = Form(parent, tr("工程设置"))
    spec = doc.spec
    name = f.field(tr("工程名"), QLineEdit(doc.project.document["name"]))
    pitch = f.number(tr("网格节距"), spec["pitch_m"] * 1000, "mm", 0.000001, 0.1)
    algo = f.field(tr("自动布线"), QComboBox())
    algo.addItems(["bands", "geosynth"])
    algo.setCurrentText(spec.get("routing", {}).get("algorithm", "bands"))
    package = f.field(tr("封装出线"), QComboBox())
    for title, key in ((tr("自动"), "auto"), (tr("四侧"), "four_sides"), (tr("两侧"), "two_sides")):
        package.addItem(title, key)
    package.setCurrentIndex(package.findData(spec.get("routing", {}).get("package_layout", "auto")))
    bumps = f.field(tr("双片接地"), QCheckBox(tr("布置铟柱及凸点下金属")))
    bumps.setEnabled(spec["backend"] == "qfoundry")
    bumps.setChecked("ground_bumps" in spec)
    if bumps.isEnabled():
        f.note(
            tr(
                "启用后将按工程参数规划双片接地铟柱，F6 可核验跨片连接。关闭后会移除该配置，可撤销。"
            )
        )
    if "placement_m" in spec:
        f.note(tr("当前工程已使用手动位置。恢复自动布局后，节距才会影响器件位置。"))
    f.note(tr("更改这些设置会使原版图和检查结果失效。"))
    return f.submit(
        lambda: doc.configure(
            name.text().strip(),
            pitch.value() / 1000,
            algo.currentText(),
            package_layout=package.currentData(),
            bumps=bumps.isChecked(),
        )
    )


def edit_position(parent, doc, name, physical=False):
    graph = graph_of(doc.project.document)
    spec = doc.spec
    if physical:
        x, y = spec.get("placement_m", place_topology(graph, pitch=spec["pitch_m"]))[name]
        f = Form(parent, tr("{} · 指定物理位置", name))
        f.note(
            tr(
                "首次指定时，系统把所有节点当前的物理位置保存到工程。此后移动拓扑节点不会改变物理坐标。"
            )
        )
        a = f.number("X", x * 1e6, "µm")
        b = f.number("Y", y * 1e6, "µm")
        return f.submit(lambda: doc.place(name, [a.value() / 1e6, b.value() / 1e6]))
    x, y = graph.positions[name]
    f = Form(parent, tr("{} · 逻辑坐标", name))
    a = f.number("X", x)
    b = f.number("Y", y)
    return f.submit(lambda: doc.edit("move", name, [a.value(), b.value()]))


def assign_model(parent, doc, name, edge):
    f = Form(parent, tr("{} · 器件映射", name))
    choice = f.field(tr("耦合器模型") if edge else tr("量子比特模型"), QComboBox())
    choices = model_choices(doc.spec["backend"], edge=edge)
    current = doc.model(name)
    if current not in choices:
        raise ValueError(tr("该模型由脚本提供，请在原脚本中更改。"))
    choice.addItems(choices)
    choice.setCurrentText(current)
    f.note(tr("保留已有参数与位置。端口、控制线和几何约束将在下一次生成版图时重新检查。"))
    if edge:
        f.note(tr("squid_bridge 还需要耦合器磁通控制线，能否完成布线取决于方向和可用空间。"))
    return f.submit(lambda: doc.assign_model(name, choice.currentText()))


def device_options(parent, doc, name):
    f = Form(parent, tr("{} · 电容岛参数", name))
    spec = doc.spec
    options = spec.get("devices", {}).get(name, {}).get("options", {})
    keys = ("island_width", "island_height", "island_gap")
    defaults = (500, 220, 50) if spec["backend"] == "reference" else (420, 200, 40)
    f.note(tr("尺寸单位为 µm。清除覆盖后使用所选模型的默认参数。"))
    controls = {}
    for k, caption, default in zip(
        keys, (tr("宽度"), tr("高度"), tr("间距")), defaults, strict=True
    ):
        val = options.get(k, default * 1e-6)
        if type(val) not in (float, int):
            raise ValueError(tr("该工程使用表达式或带单位字符串，请先在脚本中编辑参数。"))
        controls[k] = f.number(caption, val * 1e6, "µm", 0.001)
    reset = f.field(tr("恢复默认"), QCheckBox(tr("清除本节点的三项尺寸覆盖")))
    return f.submit(
        lambda: doc.parameters(
            name, {} if reset.isChecked() else {k: w.value() / 1e6 for k, w in controls.items()}
        )
    )
