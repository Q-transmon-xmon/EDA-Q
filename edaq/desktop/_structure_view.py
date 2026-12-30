"""Desktop 3D tab controls. Geometry and process evidence arrive from the layout worker."""

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import _colors
from ._i18n import add_option, bind, tr
from ._theme import DIES

_ROLES = {
    "substrate": ("基片", 0, (0.38, 0.55, 0.73)),
    "ground": ("地平面", 1, (0.36, 0.54, 0.63)),
    "base_metal": ("基础金属", 1, (0.14, 0.83, 0.8)),
    "junction": ("约瑟夫森结", 2, (0.99, 0.68, 0.24)),
    "patch": ("补丁", 2, (0.7, 0.52, 0.89)),
    "ubm": ("凸点下金属", 3, (0.83, 0.45, 0.52)),
    "bump": ("铟柱", 3, (0.91, 0.75, 0.47)),
    "bridge": ("空气桥", 2, (0.65, 0.72, 0.9)),
    "bridge_contact": ("桥接触层", 2, (0.58, 0.62, 0.78)),
    "blanket": ("整面金属膜", 1, (0.33, 0.75, 0.74)),
}

_STRUCTURE_STAGES = ("基片", "基础金属", "附加工艺层", "完整结构")
_HANDOFF_STAGES = (
    ("基片", "分别查看两片基片的外轮廓。"),
    ("整面金属膜", "用工艺卡名义厚度展示刻蚀前的整面膜。"),
    ("基础金属刻蚀", "从整面膜减去负色掩膜，显示保留的金属。"),
    ("结与补片", "叠加结和补片掩膜。厚度和高度未确认。"),
    ("空气桥", "叠加桥跨和接触开口。悬桥高度未确认。"),
    ("凸点下金属与铟柱", "叠加两片的凸点下金属与铟柱落位。柱高和压缩量未确认。"),
    ("倒装装配", "按名义片间距配准两片。可拖动分离滑块观察内侧。"),
)


class StructureView(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.viewport = None
        self.scene = None
        self.selected = None
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(8, 6, 8, 6)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.layout_box.addWidget(self.status)
        self.controls = QWidget()
        self.layout_box.addWidget(self.controls)
        grid = QVBoxLayout(self.controls)
        grid.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        grid.addLayout(row)
        self.die = self.combo(row, [("叠层", "both"), ("量子芯片", "quantum"), ("载片", "carrier")])
        self.stage = self.combo(row, [(name, i) for i, name in enumerate(_STRUCTURE_STAGES)])
        self.stage.setMinimumContentsLength(15)
        self.stage.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.stage.setCurrentIndex(3)
        self.clip = self.combo(
            row, [("关闭剖切", None), ("X 剖切", 0), ("Y 剖切", 1), ("Z 剖切", 2)]
        )
        self.level = self.slider(row, "剖切位置", 35)
        self.level.setEnabled(False)
        self.button(row, "全片", lambda: self.viewport.fit())
        self.button(row, "俯视", self.top_view)
        row = QHBoxLayout()
        grid.addLayout(row)
        self.explode = self.slider(row, "爆炸分离", 62)
        self.opacity = self.slider(row, "基片不透明度", 24)
        self.ground = QCheckBox()
        bind(self.ground, "setText", tr("地平面"))
        self.ground.setChecked(True)
        self.ground.toggled.connect(self.update_view)
        row.addWidget(self.ground)
        self.timeline = QWidget()
        grid.addWidget(self.timeline)
        row = QHBoxLayout(self.timeline)
        row.setContentsMargins(0, 0, 0, 0)
        self.button(row, "上一步", lambda: self.step_stage(-1))
        self.button(row, "下一步", lambda: self.step_stage(1))
        self.play = self.button(row, "播放工艺", self.toggle_playback)
        self.phase = QLabel()
        self.phase.setWordWrap(True)
        row.addWidget(self.phase, 1)
        self.timer = QTimer(self, interval=1750)
        self.timer.timeout.connect(lambda: self.step_stage(1))
        self.timeline.hide()
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.layout_box.addWidget(self.detail)
        self.invalidate()

    def combo(self, layout, options):
        widget = QComboBox()
        for name, value in options:
            add_option(widget, tr(name), value)
        widget.currentIndexChanged.connect(self.update_view)
        layout.addWidget(widget)
        return widget

    def slider(self, layout, name, value):
        label = QLabel()
        bind(label, "setText", tr(name))
        layout.addWidget(label)
        widget = QSlider(Qt.Orientation.Horizontal)
        widget.setMinimumWidth(48)
        widget.setRange(0, 100)
        widget.setValue(value)
        widget.valueChanged.connect(self.update_view)
        layout.addWidget(widget, 1)
        return widget

    def button(self, layout, name, callback):
        widget = QPushButton()
        bind(widget, "setText", tr(name))
        widget.clicked.connect(callback)
        layout.addWidget(widget)
        return widget

    def toggle_playback(self):
        if self.timer.isActive():
            self.stop_playback()
            return
        if self.stage.currentIndex() == self.stage.count() - 1:
            self.stage.setCurrentIndex(0)
        self.timer.start()
        bind(self.play, "setText", tr("暂停工艺"))

    def top_view(self):
        self.viewport.fit(True, underside=self.die.currentData() == "quantum")

    def stop_playback(self):
        self.timer.stop()
        bind(self.play, "setText", tr("播放工艺"))

    def step_stage(self, direction):
        end = self.stage.count() - 1
        target = max(0, min(end, self.stage.currentIndex() + direction))
        self.stage.setCurrentIndex(target)
        if target == end:
            self.stop_playback()

    def hideEvent(self, event):  # noqa: N802
        self.stop_playback()
        super().hideEvent(event)

    def prepare(self):
        if self.viewport is not None:
            return True
        if self.window.platform_is_headless():
            self.message(tr("三维视图需要支持 OpenGL 的桌面会话。"))
            return False
        try:
            from ._vtk_view import Viewport

            view = Viewport(self)
        except (ImportError, OSError, RuntimeError):
            self.message(tr("三维视图需要可选依赖 desktop-3d 和可用的 OpenGL。"))
            return False
        self.viewport = view
        self.layout_box.insertWidget(2, view, 1)
        self.viewport.picked.connect(self.pick)
        self.viewport.Initialize()
        return True

    def message(self, value):
        bind(self.status, "setText", value)

    def install(self, scene):
        self.stop_playback()
        self.detail.clear()
        self.scene = scene
        handoff = bool(scene.get("handoff"))
        names = [name for name, _ in _HANDOFF_STAGES] if handoff else _STRUCTURE_STAGES
        with QSignalBlocker(self.stage), QSignalBlocker(self.explode), QSignalBlocker(self.die):
            self.stage.clear()
            self.stage._options = {}
            for i, name in enumerate(names):
                add_option(self.stage, tr(name), i)
            self.stage.setCurrentIndex(len(names) - 1)
            self.explode.setValue(0 if handoff else 62)
            self.die.setCurrentIndex(0)
        self.timeline.setVisible(handoff)
        self.ground.setVisible(not handoff)
        basis = (
            tr("倒装工程预览 · 名义片间距 {} µm · 未知高度按掩膜示意", scene["chip_gap_um"])
            if handoff
            else (
                tr("示意层栈 · 高度与间距不可用于加工或求解")
                if scene["schematic"]
                else tr("依据 PDK 层栈 · 仅供结构审阅")
            )
        )
        text = basis + "  |  " + scene["technology"] + "  |  " + scene["source"]
        if scene["omitted"]:
            text += tr("  |  无层栈定义，未绘制：{}", ", ".join(scene["omitted"]))
        self.message(text)
        self.viewport.load(scene["layers"])
        self.controls.setEnabled(True)
        self.selected = None
        self.select_object(self.window.canvas.selected)
        self.refresh_theme()
        self.viewport.fit()

    def invalidate(self):
        self.stop_playback()
        self.scene = None
        self.selected = None
        self.controls.setEnabled(False)
        self.detail.clear()
        if self.viewport is not None:
            self.viewport.clear_scene()
        self.message(tr("从当前工程生成三维结构。"))

    def pick(self, owner, index):
        row = self.scene["layers"][index]
        name = tr(_ROLES.get(row["role"], (row["role"],))[0])
        text = DIES[row["die"]] + " · " + name
        if row["material"]:
            text += f"  |  {row['material']}"
        if row["z_um"] is None:
            text += "  |  " + tr("仅掩膜图形，物理高度未确认")
        else:
            z0, z1 = row["z_um"]
            text += f"  |  Z {z0:.4g} … {z1:.4g} µm"
        if row["mask"]:
            text += f"  |  {row['mask']}"
        # Report stack Z, unaffected by the illustrative explosion transform.
        bind(self.detail, "setText", text)
        if owner in self.window.items:
            self.window.select(owner)

    def select_object(self, name):
        if self.scene is None or self.scene.get("handoff") or name == self.selected:
            return
        self.selected = name
        self.viewport.select_object(name)
        self.update_view()

    def refresh_theme(self):
        if self.viewport is not None:
            self.viewport.set_theme(_colors.theme == "light")
            self.update_view()

    def update_view(self, *_):
        if self.scene is None:
            return
        chip = self.die.currentData()
        axis = self.clip.currentData()
        active_stage = self.stage.currentData()
        if self.scene.get("handoff"):
            bind(self.phase, "setText", tr(_HANDOFF_STAGES[active_stage][1]))
        self.level.setEnabled(axis is not None)
        visible, colors = set(), []
        for i, row in enumerate(self.scene["layers"]):
            _, stage, color = _ROLES.get(row["role"], ("", 2, (0.9, 0.78, 0.5)))
            last = row.get("last_stage")
            if (
                chip in ("both", row["die"])
                and row.get("stage", stage) <= active_stage
                and (last is None or active_stage <= last)
                and (row["role"] != "ground" or self.ground.isChecked())
            ):
                visible.add(i)
            if row["die"] == "carrier" and row["role"] == "base_metal":
                color = (0.35, 0.6, 0.96)
            if _colors.theme == "light" and row["role"] in {"ground", "base_metal"}:
                color = tuple(channel * 0.77 for channel in color)
            colors.append(color)
        spread = self.explode.value() * 0.027 if chip == "both" else 0
        if (
            self.scene.get("handoff")
            and active_stage != len(_HANDOFF_STAGES) - 1
            and chip == "both"
        ):
            spread += 1.5
        self.viewport.apply(
            visible,
            colors,
            self.opacity.value() / 100,
            spread,
            axis,
            self.level.value() / 100,
        )

    def shutdown(self):
        self.stop_playback()
        if self.viewport is not None:
            self.viewport.Finalize()
