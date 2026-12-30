"""Native desktop editor and dockable object views."""

import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDockWidget,
    QFileDialog,
    QHeaderView,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from edaq.layout.placement import place_topology

from . import _dialogs
from ._actions import Editor
from ._canvas import Canvas, pen
from ._colors import ink, style_widget
from ._document import Document, graph_of, logical_snapshot, make_project
from ._i18n import bind, display, local_labels, menu, tr
from ._review_view import ReviewView
from ._structure_view import StructureView
from ._theme import (
    DIES,
    DIM,
    ROLES,
    TEAL,
    TEXT,
    font,
    glyph,
    icon,
    label,
    line,
    pane,
    tool,
)

ATTRS = local_labels(
    {
        "jj_width": "约瑟夫森结线宽",
        "island_width": "电容岛宽度",
        "island_height": "电容岛高度",
        "island_gap": "岛间距",
        "width": "中心线宽",
        "gap": "槽宽",
        "trace_width": "桥线宽度",
        "length": "中心线长度",
        "radius": "弯曲半径",
    }
)
CHECKS = local_labels(
    {
        "process_layer_mapping": "工艺图层映射",
        "typed_topology": "拓扑与连接类型",
        "terminal_capacity_and_termination": "端子容量与端接",
        "all_signal_pairs_no_overlap": "信号线重叠",
        "signal_spacing": "信号线间距",
        "cpw_ground_web": "共面波导地线隔离",
        "device_separation": "器件间距",
        "device_isolation_and_unused_port_seals": "器件隔离与未用端口",
        "physical_capacitive_gaps": "电容耦合间隙",
        "junction_patch_island_contacts": "结与电容岛接触",
        "pad_to_end_connectivity_and_flux_grounding": "焊盘连通与接地",
        "target_registration": "目标对准",
        "resonator_lengths": "谐振腔长度",
        "unique_package_ports": "封装端口唯一性",
        **{
            key + "_" + dim: tr(die) + " · " + tr(text)
            for key, die in {"quantum": "量子芯片", "carrier": "载片"}.items()
            for dim, text in [("width", "线宽"), ("space", "间距"), ("enclosure", "包围关系")]
        },
    }
)


def heading(s, key=None, detail=None):
    w, layout = pane(False, 8, (13, 0, 12, 0), "section")
    w.setFixedHeight(34)
    if key:
        layout.addWidget(glyph(key, DIM, 16))
    layout.addWidget(label(s, TEXT, 13, False, True))
    layout.addStretch()
    if detail:
        layout.addWidget(label(detail, DIM, 11, True))
    return w


class Navigator(QWidget):
    def __init__(self, canvas):
        super().__init__()
        self.c = canvas
        self.setFixedHeight(129)
        self.setCursor(Qt.CursorShape.CrossCursor)
        bind(self, "setToolTip", tr("单击或拖动定位到指定区域"))
        canvas.moved.connect(self.update)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), ink("#101721"))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.scale()
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(s, -s)
        p.setPen(pen("#4b6278", 1))
        if not self.c.data["size"]:
            p.end()
            return
        w, h = self.c.data["size"]["carrier"]
        p.drawRect(QRectF(-w / 2, -h / 2, w, h))
        for n, path in self.c.overview.items():
            role = self.c.items[n]["role"]
            if role not in self.c.visible:
                continue
            p.setPen(pen(ROLES[role][1], 0.45))
            p.drawPath(path)
        p.setBrush(ink("#2954dece"))
        p.setPen(pen(TEAL, 1.3))
        p.drawRect(self.c.xf().inverted()[0].mapRect(QRectF(self.c.rect())))
        p.end()

    def scale(self):
        w, h = self.c.data["size"].get("carrier", (1, 1))
        return min((self.height() - 14) / h, (self.width() - 24) / w)

    def mousePressEvent(self, e):  # noqa: N802
        self.c.center(
            QPointF(
                (e.position().x() - self.width() / 2) / self.scale(),
                (self.height() / 2 - e.position().y()) / self.scale(),
            )
        )

    def mouseMoveEvent(self, e):  # noqa: N802
        if e.buttons() & Qt.MouseButton.LeftButton:
            self.mousePressEvent(e)


class Window(QMainWindow):
    def open_path(self, path, profile=None):
        self.editor.open_path(path, profile)

    def closeEvent(self, event):  # noqa: N802
        study = getattr(self, "reference_study", None)
        if study and study.task is not None:
            event.ignore()
            study.show()
            self.message(tr("请等待当前任务结束，再关闭工作台。"))
            return
        self.editor.close(event)
        app = QApplication.instance()
        if event.isAccepted():
            self.structure.shutdown()
            if app and not app.property("edaqSafeMode"):
                self.preferences.workspace.save()

    def __init__(self):
        super().__init__()
        self.editor = Editor(self, Document(make_project()))
        self.setWindowIcon(icon("logo", TEAL, 32))
        self.setMinimumSize(990, 600)
        self.resize(1650, 985)
        self.data = logical_snapshot(self.editor.doc.project.document, self.editor.doc.profile)
        self.items = self.data["items"]
        self.nodes = {}
        self.canvas = Canvas(self.data)
        self.canvas.picked.connect(self.canvas_selected)
        self.canvas.edited.connect(self.editor.edit)
        self.canvas.hint.connect(self.message)
        self.canvas.selected = "Q04"
        self._projected_selection = None
        self.review = ReviewView(self)
        self.left_stack = QStackedWidget()
        self.left_stack.addWidget(self.make_left())
        self.left_stack.addWidget(self.review.left)
        self.left = self.dock(
            tr("设计浏览器"), self.left_stack, Qt.DockWidgetArea.LeftDockWidgetArea
        )
        self.prop = QScrollArea()
        self.prop.setMinimumWidth(248)
        self.prop.setWidgetResizable(True)
        self.prop.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.right = self.dock(tr("对象属性"), self.prop, Qt.DockWidgetArea.RightDockWidgetArea)
        self.resizeDocks([self.left, self.right], [240, 282], Qt.Orientation.Horizontal)
        self.commands = {}
        self.menu()
        self.toolbar()
        mid, v = pane(True)
        self.setCentralWidget(mid)
        v.addWidget(self.make_views())
        self.structure = StructureView(self)
        self.viewport_stack = QStackedWidget()
        self.viewport_stack.addWidget(self.canvas)
        self.viewport_stack.addWidget(self.structure)
        v.addWidget(self.viewport_stack, 1)
        self.design_bottom = self.make_bottom()
        v.addWidget(self.design_bottom)
        v.addWidget(self.review.bottom)
        self.bmode = "links"
        self.btabs["links"].setChecked(True)
        self.footer = QStatusBar()
        self.footer.setSizeGripEnabled(False)
        self.footer.addPermanentWidget(self.make_status(), 1)
        self.setStatusBar(self.footer)
        self.canvas.status.connect(self.coords.setText)
        self.canvas.moved.connect(self.scale_text)
        self.shortcuts = []
        for key, fn in (
            ("1", lambda: self.mode("graph")),
            ("2", lambda: self.mode("layout")),
            ("3", lambda: self.mode("mask")),
            ("4", self.open_structure),
            ("F", self.fit_current),
            ("A", lambda: self.canvas.fit()),
            ("Z", self.canvas.focus_item),
            ("M", lambda: self.choose_tool("measure")),
            ("N", lambda: self.choose_tool("add")),
            ("E", lambda: self.choose_tool("connect")),
            ("Delete", self.editor.delete_selected),
            ("Esc", self.cancel),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(fn)
            self.shortcuts.append(shortcut)
            self.commands[key] = shortcut
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        app.focusChanged.connect(self.focus_changed)
        self.preferences.ready()
        self.editor.refresh(reset=True)
        self.message(tr("拖动节点调整拓扑   ·   N 添加   ·   E 连边   ·   F5 生成版图"))

    def dock(self, title, widget, area):
        d = QDockWidget(title, self)
        d.setObjectName("browser" if area == Qt.DockWidgetArea.LeftDockWidgetArea else "properties")
        bind(d, "setWindowTitle", title)
        d.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        d.setWidget(widget)
        self.addDockWidget(area, d)
        return d

    def focus_changed(self, old, new):
        for sh in self.shortcuts:
            sh.setEnabled(not isinstance(new, QLineEdit) or sh.key().toString() == "Esc")

    def cancel(self):
        self.search.clear()
        self.review.search.clear()
        self.choose_tool("pick")
        self.message("")

    def focus_search(self):
        self.left.show()
        self.left.raise_()
        search = self.review.search if self.canvas.mode == "mask" else self.search
        search.setFocus()
        search.selectAll()

    def message(self, text, error=False):
        bind(self.notice, "setText", text)
        bind(self.notice, "setToolTip", text)
        style_widget(
            self.notice, "color:" + ("#ff9384" if error else "#99b5c9") + ";background:transparent;"
        )

    def help(self):
        QMessageBox.information(
            self,
            tr("EDA-Q · 桌面工作台"),
            display(
                tr(
                    "Ctrl+N 新建\u3000Ctrl+O 打开\u3000Ctrl+S 保存\u3000Ctrl+Z 撤销\u3000Ctrl+Y 重做\nN 添加节点\u3000E 依次选择两端连边\u3000Delete 删除节点或边\u3000Esc 退出工具\n鼠标拖动节点吸附逻辑网格。手动放置后，逻辑布局与物理位置独立。\n1 拓扑\u30002 版图\u3000F5 生成\u3000F 全片\u3000A 阵列\u3000Z 聚焦\u3000M 自由测距\n滚轮缩放，中键平移，双击定位。切换查看双片装配坐标下的正金属。\n3 掩膜验证\u3000F6 重建回读\u3000F7 对照已有文件\u3000F8 原厂 DRC 复查\nF9 器件研究、等效电路、候选调优与局部电磁提取\n参考 PDK 无约瑟夫森结。几何与读回检查不等于产线放行。"
                )
            ),
        )

    def menu(self):
        def action(m, name, fn, shortcut=None):
            a = m.addAction(display(name))
            bind(a, "setText", name)
            a.triggered.connect(lambda _=False: fn())
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
                self.commands[shortcut] = a
            return a

        m = menu(self.menuBar(), tr("文件"))
        action(m, tr("新建工程…"), self.editor.new_doc, "Ctrl+N")
        action(m, tr("打开工程…"), self.editor.open_dialog, "Ctrl+O")
        action(m, tr("保存工程"), self.editor.save, "Ctrl+S")
        action(m, tr("另存为…"), lambda: self.editor.save(True), "Ctrl+Shift+S")
        action(m, tr("另存当前配置…"), lambda: self.editor.save(True, True))
        m.addSeparator()
        action(m, tr("导出当前视图 PNG…"), self.save_picture)
        self.export_action = action(m, tr("导出 GDS 与 OASIS…"), self.editor.export, "Ctrl+E")
        self.folder_action = action(
            m,
            tr("打开最近导出目录"),
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.editor.last_output or "")),
        )
        self.folder_action.setEnabled(False)
        self.auto_open = m.addAction(tr("导出后打开目录"))
        bind(self.auto_open, "setText", tr("导出后打开目录"))
        self.auto_open.setCheckable(True)
        action(m, tr("退出"), self.close, "Ctrl+Q")
        m = menu(self.menuBar(), tr("编辑"))
        self.undo_action = action(m, tr("撤销"), self.editor.history, "Ctrl+Z")
        self.redo_action = action(m, tr("重做"), lambda: self.editor.history(True), "Ctrl+Y")
        action(m, tr("添加节点    N"), lambda: self.choose_tool("add"))
        action(m, tr("连接节点    E"), lambda: self.choose_tool("connect"))
        action(m, tr("删除选中项    Delete"), self.editor.delete_selected)
        action(m, tr("查找对象"), self.focus_search, "Ctrl+K")
        m = menu(self.menuBar(), tr("设计"))
        action(m, tr("工程设置…"), self.options)
        action(m, tr("指定本机 QFoundry 根目录…"), self.editor.choose_pdk)
        self.auto_action = action(
            m,
            tr("恢复全部自动布局"),
            lambda: self.editor.apply_change(lambda: self.editor.doc.place("", None)),
        )
        self.build_action = action(m, tr("生成版图"), self.editor.start_job, "F5")
        self.stop_action = action(m, tr("取消构建"), self.editor.cancel_job, "Shift+F5")
        m = menu(self.menuBar(), tr("验证"))
        self.review_actions = [
            action(m, tr("重建并回读掩膜"), self.editor.inspect_masks, "F6"),
            action(
                m,
                tr("对照外部 GDS / OASIS…"),
                lambda: self.editor.inspect_masks(external=True),
                "F7",
            ),
        ]
        self.drc_actions = [
            action(m, tr("重建并运行原厂 DRC"), lambda: self.editor.inspect_masks(drc=True), "F8"),
            action(
                m,
                tr("对照外部掩膜并运行原厂 DRC…"),
                lambda: self.editor.inspect_masks(external=True, drc=True),
            ),
        ]
        self.repeat_action = action(m, tr("按上次设置复查"), self.editor.repeat_review, "Ctrl+R")
        action(m, tr("指定 KLayout 主程序…"), self.editor.choose_klayout)
        m.addSeparator()
        self.save_review = action(m, tr("保存验证证据 ZIP…"), self.review.save)
        self.save_review.setEnabled(False)
        m = menu(self.menuBar(), tr("分析"))
        self.study_action = action(m, tr("研究所选器件…"), self.editor.research, "F9")
        action(m, tr("打开研究任务目录"), self.editor.study_files)
        self.q36_action = action(m, tr("Q36 设计评审"), self.open_reference_study)
        m = menu(self.menuBar(), tr("视图"))
        action(m, tr("三维结构"), self.open_structure)
        action(m, tr("查看 Flip-Chip V1 Q36 参考工艺"), lambda: self.open_delivery_structure(""))
        action(m, tr("打开 Flip-Chip V1 交付 ZIP…"), self.choose_delivery_structure)
        m.addAction(self.left.toggleViewAction())
        m.addAction(self.right.toggleViewAction())
        action(m, tr("收放侧栏"), self.toggle_sides, "F11")
        action(m, tr("收放检查区"), self.toggle_bottom, "Ctrl+J")
        from ._preferences import Preferences

        self.preferences = Preferences(self)
        action(menu(self.menuBar(), tr("帮助")), tr("操作与快捷键"), self.help, "F1")
        self.project_label = label("", TEAL, 13, True)
        self.project_label.setMaximumWidth(245)
        corner, row = pane(False, 5, (8, 0, 10, 0), "header")
        row.addWidget(self.project_label)
        row.addSpacing(8)
        row.addWidget(line(True))
        self.language_button = tool("", "EN", "", self.preferences.toggle_language)
        self.theme_button = tool("", "", "", self.preferences.toggle_theme)
        for button in (self.language_button, self.theme_button):
            button.setFixedSize(44, 26)
            row.addWidget(button)
        self.preferences.sync_buttons()
        self.menu_corner = corner
        self.menuBar().setCornerWidget(corner, Qt.Corner.TopRightCorner)

    def options(self):
        self.editor.apply_change(lambda: _dialogs.project_options(self, self.editor.doc))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "compact_buttons"):
            return
        width = event.size().width()
        for button in self.compact_buttons:
            mode = (
                Qt.ToolButtonStyle.ToolButtonIconOnly
                if width < 1370
                else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )
            if button.toolButtonStyle() != mode:
                button.setToolButtonStyle(mode)
        self.brand.setVisible(width >= 1100)

    def toolbar(self):
        self.compact_buttons: list[QToolButton] = []
        bar = QToolBar(tr("设计工具"), self)
        bar.setObjectName("design-tools")
        bind(bar, "setWindowTitle", tr("设计工具"))
        bar.setMovable(False)
        self.addToolBar(bar)

        def btn(key, text, tip, fn, check=False, color=TEXT):
            b = tool(key, text, tip, lambda checked=False: fn(), check, color)
            if text:
                self.compact_buttons.append(b)
            bar.addWidget(b)
            return b

        bar.addWidget(glyph("logo", TEAL, 23))
        self.brand = bar.addWidget(label(" EDA-Q  ", TEXT, 17, False, True))
        btn("new", "", tr("新建工程   Ctrl+N"), self.editor.new_doc)
        btn("home", "", tr("打开工程   Ctrl+O"), self.editor.open_dialog)
        btn("save", "", tr("保存   Ctrl+S"), self.editor.save)
        self.undo_b = btn("undo", "", tr("撤销   Ctrl+Z"), self.editor.history)
        self.redo_b = btn("redo", "", tr("重做   Ctrl+Y"), lambda: self.editor.history(True))
        bar.addSeparator()
        self.tools = {}
        for k, sym, title, tip in (
            ("pick", "arrow", tr("选择"), tr("选择或拖动节点   Esc")),
            ("add", "add", tr("节点"), tr("单击网格添加   N")),
            ("connect", "link", tr("连边"), tr("依次点选两个节点   E")),
            ("pan", "hand", "", tr("平移   中键")),
            ("measure", "ruler", tr("测距"), tr("两点测距   M")),
        ):
            self.tools[k] = btn(sym, title, tip, lambda name=k: self.choose_tool(name), True)
        btn("delete", "", tr("删除选中节点或边   Delete"), self.editor.delete_selected)
        bar.addSeparator()
        btn("fit", tr("全片"), tr("适应视图   F"), lambda: self.canvas.fit(True))
        btn("center", tr("定位"), tr("聚焦选中对象   Z"), self.canvas.focus_item)
        for k, tip in (("grid", tr("显示网格")), ("labels", tr("显示编号"))):
            b = tool(k, "", tip, lambda on, key=k: self.layer_option(key, on), True)
            bar.addWidget(b)
            b.setChecked(True)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        style_widget(spacer, "background:transparent")
        bar.addWidget(spacer)
        btn("edit", tr("设置"), tr("调整工程名、节距和路由算法"), self.options)
        # A stack ensures that cancel and build have the same location.
        self.run_stack = QStackedWidget()
        self.build_button = tool(
            "run",
            tr("生成版图"),
            tr("生成并验证   F5"),
            lambda: self.editor.start_job(),
            False,
            "#122f32",
        )
        self.build_button.setObjectName("run")
        self.stop_button = tool(
            "stop", tr("取消任务"), tr("取消后台任务"), self.editor.cancel_job, False, "#ff9279"
        )
        for b in (self.build_button, self.stop_button):
            self.run_stack.addWidget(b)
        self.run_stack.setFixedSize(
            max(112, self.build_button.sizeHint().width(), self.stop_button.sizeHint().width()), 30
        )
        bar.addWidget(self.run_stack)
        self.export_button = btn(
            "export", tr("导出"), tr("双片 GDS / OASIS 与连通性读回"), self.editor.export
        )

    def layer_option(self, k, on):
        setattr(self.canvas, k, on)
        self.canvas.update()

    def make_left(self):
        w, layout = pane(True, name="left")
        w.setMinimumWidth(207)
        bar, b = pane(False, 0, (10, 9, 10, 9))
        self.search = QLineEdit()
        bind(self.search, "setPlaceholderText", tr("查找对象   Ctrl+K"))
        self.search_icon = self.search.addAction(
            icon("zoom", DIM), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.pick_first)
        b.addWidget(self.search)
        layout.addWidget(bar)
        tree = self.tree = QTreeWidget()
        tree.setHeaderHidden(True)
        tree.setIndentation(15)
        tree.setColumnCount(2)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        tree.setColumnWidth(1, 36)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tree.setIconSize(QSize(15, 15))
        tree.setUniformRowHeights(True)
        tree.currentItemChanged.connect(self.tree_changed)
        tree.itemDoubleClicked.connect(
            lambda it, _: self.canvas.focus_item() if it.text(0) in self.nodes else None
        )
        layout.addWidget(tree, 1)
        self.navtitle = heading(tr("导航器"), "center", "OVERVIEW")
        self.nav = Navigator(self.canvas)
        layout.addWidget(self.navtitle)
        layout.addWidget(self.nav)
        return w

    def rebuild_tree(self):
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        tree = self.tree
        tree.blockSignals(True)
        tree.clear()
        self.nodes = {}
        self.branches = {}
        self.dies = {}
        self.eyes = {}
        for die, title in DIES.items():
            root = QTreeWidgetItem(tree, [title])
            self.dies[die] = root
            root.setIcon(0, icon("chip" if die == "quantum" else "layers", DIM))
            root.setExpanded(True)
            root.setFont(0, font(13, False, True))
            for role, (title, col, sym) in ROLES.items():
                names = sorted(
                    k for k, v in self.items.items() if v["role"] == role and v["chip"] == die
                )
                if not names:
                    continue
                group = QTreeWidgetItem(root, [title + "   " + str(len(names))])
                group.setIcon(0, icon(sym, col))
                self.branches[role] = group
                btn = tool(
                    "eye",
                    "",
                    tr("切换") + title + tr("可见性"),
                    lambda _, r=role: self.visibility(r),
                    False,
                    DIM,
                )
                self.eyes[role] = btn
                btn.setFixedSize(28, 25)
                tree.setItemWidget(group, 1, btn)
                for name in names:
                    child = QTreeWidgetItem(group, [name])
                    child.setFont(0, font(12, True))
                    child.setIcon(0, icon(sym, col, 14))
                    self.nodes[name] = child
            root.setHidden(root.childCount() == 0)
        tree.blockSignals(False)

    def tree_changed(self, it, prev):
        if it and it.text(0) in self.nodes:
            self.select(it.text(0))

    def filter(self, text):
        s = text.upper().strip()
        for n, child in self.nodes.items():
            role = self.items[n]["role"]
            child.setHidden(bool(s) and s not in (n + " " + ROLES[role][0] + " " + role).upper())
        for g in self.branches.values():
            g.setHidden(all(g.child(i).isHidden() for i in range(g.childCount())))
            g.setExpanded(bool(s))
        for root in self.dies.values():
            root.setHidden(all(root.child(i).isHidden() for i in range(root.childCount())))
            if s:
                root.setExpanded(True)

    def pick_first(self):
        n = next((n for n, v in self.nodes.items() if not v.isHidden()), None)
        if n:
            self.search.clear()
            self.select(n)
            self.canvas.focus_item()
            self.canvas.setFocus()

    def make_views(self):
        w, layout = pane(False, 3, (0, 0, 9, 0), "bar")
        w.setFixedHeight(37)
        self.tabs = {}
        for mode, key, title in (
            ("graph", "graph", tr("逻辑拓扑")),
            ("layout", "layers", tr("物理版图")),
            ("mask", "check", tr("掩膜验证")),
            ("structure", "layers", tr("三维结构")),
        ):
            b = tool(key, title, tr("切换到") + title, lambda _, m=mode: self.mode(m), True)
            b.setObjectName("tab")
            b.setFixedHeight(36)
            layout.addWidget(b)
            self.tabs[mode] = b
        layout.addStretch()
        layout.addWidget(self.review.controls)
        self.planes = {}
        for key, title in (
            ("both", tr("叠层")),
            ("quantum", tr("量子芯片")),
            ("carrier", tr("载片")),
        ):
            b = tool(
                "", title, tr("装配坐标 · ") + title, lambda _, k=key: self.show_plane(k), True
            )
            layout.addWidget(b)
            self.planes[key] = b
        self.planes["both"].setChecked(True)
        return w

    def in_structure(self):
        return self.viewport_stack.currentWidget() is self.structure

    @staticmethod
    def platform_is_headless():
        return QApplication.platformName() in {"offscreen", "minimal"}

    def show_structure(self):
        self.viewport_stack.setCurrentWidget(self.structure)
        for key, button in self.tabs.items():
            button.setChecked(key == "structure")
        for button in self.planes.values():
            button.hide()
        self.review.controls.hide()
        for name in ("add", "connect", "measure"):
            self.tools[name].setEnabled(False)
        bind(self.hint, "setText", tr("旋转 · 滚轮缩放 · 中键平移"))
        if self.structure.viewport is not None:
            self.structure.viewport.draw()

    def open_structure(self):
        if self.structure.scene and self.structure.scene.get("handoff"):
            if self.editor.job:
                self.message(tr("请等待当前任务结束，再重开三维视图。"))
                return
            self.structure.invalidate()
        if self.data["size"] and self.canvas.mode != "layout":
            self.mode("layout")
        self.show_structure()
        if not self.structure.prepare() or self.structure.scene is not None:
            return
        if self.editor.job:
            if not self.editor.job.structure:
                self.structure.message(tr("请等待当前任务结束，再重开三维视图。"))
            return
        self.structure.message(tr("正在后台构建三维结构…"))
        self.editor.start_job(structure=True)

    def open_reference_study(self):
        from ._q36_view import ReferenceStudy

        if not hasattr(self, "reference_study"):
            self.reference_study = ReferenceStudy(self)
        self.reference_study.show()
        self.reference_study.raise_()
        self.reference_study.activateWindow()

    def choose_delivery_structure(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("打开 Flip-Chip V1 交付 ZIP…"), "", "ZIP (*.zip)"
        )
        if path:
            self.open_delivery_structure(path)

    def open_delivery_structure(self, path):
        self.show_structure()
        if self.editor.job:
            self.message(tr("请等待当前任务结束，再重开三维视图。"))
            return
        if not self.structure.prepare():
            return
        self.structure.stop_playback()
        self.structure.message(tr("正在后台构建三维结构…"))
        self.editor.start_job(structure=True, structure_delivery=path)

    def fit_current(self):
        if not self.in_structure():
            self.canvas.fit(True)
        elif self.structure.scene is not None:
            self.structure.viewport.fit()

    def mode(self, mode):
        if mode == "structure":
            self.open_structure()
            return
        c = self.canvas
        if mode == "layout" and not self.data["size"]:
            self.tabs["layout"].setChecked(False)
            if not self.editor.job:
                self.editor.start_job()
            return
        mask = mode == "mask"
        if mask and not self.review.scene:
            self.tabs["mask"].setChecked(False)
            self.editor.inspect_masks()
            return
        self.viewport_stack.setCurrentWidget(c)
        prior = c.mode
        c.mode = mode
        if mask and "mask" not in c.cameras:
            c.fit(True)
        self.review.bottom.setVisible(mask)
        self.design_bottom.setVisible(not mask)
        self.review.controls.setVisible(mask)
        self.left_stack.setCurrentIndex(int(mask))
        bind(self.left, "setWindowTitle", tr("工艺层与验证") if mask else tr("设计浏览器"))
        bind(self.right, "setWindowTitle", tr("问题与对象") if mask else tr("对象属性"))
        c.hover = None
        phys = mode == "layout"
        self.choose_tool("pick")
        for k in ("add", "connect"):
            self.tools[k].setEnabled(mode == "graph")
        self.tools["measure"].setEnabled(phys or mask)
        for b in self.planes.values():
            b.setVisible(phys)
        self.nav.setVisible(phys)
        self.navtitle.setVisible(phys)
        for b in self.eyes.values():
            b.setVisible(phys)
        for k, b in self.tabs.items():
            b.setChecked(mode == k)
        if mode == "graph" and self.items[c.selected]["chip"] == "carrier":
            related = self.items[c.selected]["links"]
            name = next((n for n in related if n in c.nodepos), None)
            if not name and related:
                name = next((n for n in self.items[related[0]]["links"] if n in c.nodepos), None)
            origin = c.selected
            if name is not None:
                self.select(name)
                self._projected_selection = (origin, name)
        if phys:
            if prior == "graph" and self._projected_selection:
                origin, projected = self._projected_selection
                if c.selected == projected:
                    self.select(origin)
                self._projected_selection = None
            self.reveal(c.selected)
        if mask or prior == "mask":
            self.inspect(c.selected)
        self.toggle_selected_state()
        self.coords.clear()
        c.changed()
        c.setFocus()

    def toggle_selected_state(self):
        key = self.canvas.selected
        role = self.items[key]["role"]
        hidden = self.canvas.mode == "layout" and role not in self.canvas.visible
        suffix = tr("   (已隐藏)") if hidden else ""
        if self.canvas.mode == "graph" and self._projected_selection:
            source, target = self._projected_selection
            if key == target:
                suffix = tr("   ·   来自 {}", source)
        bind(self.active, "setText", key + "   ·   " + ROLES[role][0] + suffix)

    def visibility(self, r):
        self.canvas.visible.symmetric_difference_update({r})
        self.sync_eyes()

    def sync_eyes(self):
        vis = self.canvas.visible
        for k, b in self.eyes.items():
            b.setIcon(icon("eye" if k in vis else "hidden", DIM if k in vis else "#697487"))
        for plane, b in self.planes.items():
            roles = {
                v["role"] for v in self.items.values() if plane == "both" or plane == v["chip"]
            }
            b.setChecked(vis == roles)
        self.toggle_selected_state()
        self.canvas.changed()

    def show_plane(self, k):
        self.canvas.visible = {
            v["role"] for v in self.items.values() if k == "both" or k == v["chip"]
        }
        self.sync_eyes()

    def reveal(self, n):
        role = self.items[n]["role"]
        if role not in self.canvas.visible:
            self.canvas.visible.add(role)
            self.sync_eyes()

    def canvas_selected(self, n):
        if self.canvas.mode == "mask" and self.review.scene is not None:
            self.review.scene.marker = None
            self.review.scene.highlight = n
            self.review.table.clearSelection()
        self.select(n)

    def select(self, n):
        if self.nodes[n].isHidden():
            self.search.clear()
        c = self.canvas
        c.selected = n
        if c.mode == "graph" and self._projected_selection and n != self._projected_selection[1]:
            self._projected_selection = None
        if c.mode == "graph" and self.items[n]["chip"] == "carrier":
            self.mode("layout")
        if c.mode == "mask" and self.review.scene is not None:
            scene = self.review.scene
            if scene.marker is None or n not in scene.marker.get("objects", []):
                scene.marker = None
                scene.highlight = n
                if not scene.included(self.items[n]["chip"]):
                    self.review.frame.setCurrentIndex(0)
        if c.mode == "layout":
            self.reveal(n)
        self.tree.blockSignals(True)
        self.tree.setCurrentItem(self.nodes[n])
        self.tree.scrollToItem(self.nodes[n])
        self.tree.blockSignals(False)
        self.inspect(n)
        self.structure.select_object(n)
        if hasattr(self, "bmode") and self.bmode == "links":
            self.populate()
        self.toggle_selected_state()
        c.update()

    def inspect(self, n):
        obj = self.items[n]
        role = obj["role"]
        title, col, sym = ROLES[role]
        w, layout = pane(True)
        if self.canvas.mode == "mask":
            self.review.inspect(layout)
            scene = self.review.scene
            if scene and scene.marker and not scene.marker.get("objects"):
                layout.addStretch()
                self.prop.setWidget(w)
                return
        head, h = pane(False, 10, (14, 14, 12, 12))
        h.addWidget(glyph(sym, col, 26))
        info, iv = pane(True, 2)
        iv.addWidget(label(n, TEXT, 19, True, True))
        iv.addWidget(label(title + "   /   " + DIES[obj["chip"]], DIM, 12))
        h.addWidget(info, 1)
        h.addWidget(tool("center", "", tr("定位到对象   Z"), self.canvas.focus_item))
        layout.addWidget(head)
        actions, buttons = pane(False, 3, (12, 0, 12, 9))
        research = tool(
            "wave",
            tr("器件研究    F9"),
            tr("研究当前器件的电路与电磁特性"),
            lambda: self.editor.research(n),
        )
        research.setObjectName("value")
        buttons.addWidget(research)
        layout.addWidget(actions)

        def field(key, value, unit="", tip=""):
            row, r = pane(False, 5, (15, 0, 15, 0))
            row.setFixedHeight(29)
            r.addWidget(label(key, DIM, 12))
            r.addStretch()
            val = label(value, TEXT, 13, True)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            r.addWidget(val)
            if unit:
                r.addWidget(label(unit, DIM, 12))
            if tip:
                bind(row, "setToolTip", tip)
            layout.addWidget(row)

        spec = self.editor.doc.spec
        if role in ("qubit", "coupler"):
            layout.addWidget(heading(tr("设计输入"), None, "EDIT"))
            field(tr("模型"), self.editor.doc.model(n))
            if spec["backend"] == "qfoundry":
                row, rr = pane(False, 4, (10, 0, 10, 0))
                rr.addWidget(
                    tool(
                        "chip",
                        tr("更换器件模型…"),
                        tr("修改所选节点或边的器件映射"),
                        lambda: self.editor.apply_change(
                            lambda: _dialogs.assign_model(
                                self, self.editor.doc, n, role == "coupler"
                            )
                        ),
                    )
                )
                rr.addStretch()
                layout.addWidget(row)
        if n in self.data["positions"]:
            x, y = self.data["positions"][n]
            field(tr("逻辑坐标"), f"({x:g}, {y:g})")
            coords = spec.get("placement_m") or place_topology(
                graph_of(self.editor.doc.project.document), pitch=spec["pitch_m"]
            )
            x, y = coords[n]
            field(
                tr("手动位置") if "placement_m" in spec else tr("自动位置"),
                f"{x * 1e6:g}, {y * 1e6:g}",
                "µm",
            )
            row, rr = pane(False, 4, (8, 4, 8, 4))
            for title, key, fn in (
                (tr("逻辑"), "graph", lambda: _dialogs.edit_position(self, self.editor.doc, n)),
                (
                    tr("放置"),
                    "center",
                    lambda: _dialogs.edit_position(self, self.editor.doc, n, True),
                ),
                (tr("尺寸"), "edit", lambda: _dialogs.device_options(self, self.editor.doc, n)),
            ):
                rr.addWidget(
                    tool(
                        key, title, tr("编辑") + title, lambda _, f=fn: self.editor.apply_change(f)
                    )
                )
            layout.addWidget(row)
        if self.data["size"]:
            layout.addWidget(
                heading(
                    tr("装配位置") if self.canvas.mode == "mask" else tr("物理位置"), None, "µm"
                )
            )
            pos = self.canvas.bounds[n].center()
            field(tr("包络中心 X"), f"{pos.x():,.3f}", "µm")
            field(tr("包络中心 Y"), f"{pos.y():,.3f}", "µm")
        if obj["attrs"]:
            layout.addWidget(heading(tr("器件参数"), None, "GEOMETRY"))
        for k, v in obj["attrs"].items():
            field(ATTRS[k], f"{v:,.3f}", "µm", k)
        layout.addWidget(heading(tr("直接关联"), None, str(len(obj["links"]))))
        for name in obj["links"]:
            target = self.items[name]
            desc, cc, ic = ROLES[target["role"]]
            if target["role"] == "coupler":
                desc = " ↔ ".join(self.canvas.edges[name])
            row, rr = pane(False, 6, (11, 0, 11, 0))
            b = tool(ic, name, tr("选择 ") + name, lambda _, nm=name: self.select(nm), False, cc)
            b.setObjectName("link")
            b.setFont(font(13, True))
            rr.addWidget(b)
            rr.addStretch()
            rr.addWidget(label(desc, DIM, 12))
            rr.addWidget(
                tool(
                    "right",
                    "",
                    tr("选择并定位 ") + name,
                    lambda _, nm=name: self.locate(nm),
                    False,
                    DIM,
                )
            )
            layout.addWidget(row)
        layout.addSpacing(8)
        layout.addWidget(line())
        sub, sl = pane(True, 4, (13, 12, 12, 9))
        field(tr("网格节距"), f"{spec['pitch_m'] * 1000:g}", "mm")
        field(tr("布线算法"), spec.get("routing", {}).get("algorithm", "bands"))
        if "ground_bumps" in spec:
            field(tr("双片接地"), tr("铟柱 + UBM"))
        sl.addWidget(label(tr("工艺来源"), DIM, 12))
        sl.addWidget(label(self.data.get("technology", spec["backend"]), TEXT, 12, True))
        layout.addWidget(sub)
        layout.addStretch()
        self.prop.setWidget(w)

    def locate(self, n):
        self.select(n)
        self.canvas.focus_item()

    def make_bottom(self):
        w, v = pane(True)
        hdr, h = pane(False, 0, (0, 0, 7, 0), "bar")
        hdr.setFixedHeight(33)
        self.btabs = {}
        for key, ic, txt in (("check", "check", tr("几何检查")), ("links", "link", tr("连接关系"))):
            b = tool(ic, txt, txt, lambda _, k=key: self.bottom_mode(k), True)
            b.setObjectName("tab")
            b.setFixedHeight(33)
            h.addWidget(b)
            self.btabs[key] = b
        h.addStretch()
        self.summary = label("", DIM, 12)
        h.addWidget(self.summary)
        self.collapse = tool("down", "", tr("收放检查区   Ctrl+J"), self.toggle_bottom)
        h.addWidget(self.collapse)
        v.addWidget(hdr)
        t = self.table = QTableWidget()
        t.setColumnCount(3)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setShowGrid(False)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.setFont(font(12))
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(25)
        t.horizontalHeader().setFixedHeight(25)
        t.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(0, 115)
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        t.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        t.setFixedHeight(126)
        t.cellDoubleClicked.connect(self.table_pick)
        v.addWidget(t)
        return w

    def table_pick(self, row, col):
        item = self.table.item(row, 0)
        if self.bmode == "links" and item is not None:
            self.locate(item.text())

    def populate(self):
        t = self.table
        if self.bmode == "check":
            t.setHorizontalHeaderLabels([tr("状态"), tr("检查项"), tr("规则标识")])
            rows = [
                (tr("通过") if v else tr("未通过"), CHECKS.get(k, k), k)
                for k, v in self.data["checks"]
            ]
            bind(
                self.summary,
                "setText",
                (
                    tr("{} 项几何检查通过   ·   非产线 DRC   ", len(rows))
                    if rows
                    else tr("未生成当前版图   ·   F5 构建   ")
                ),
            )
        else:
            t.setHorizontalHeaderLabels([tr("对象"), tr("类型"), tr("所在芯片")])
            rows = [
                (n, ROLES[self.items[n]["role"]][0], DIES[self.items[n]["chip"]])
                for n in self.items[self.canvas.selected]["links"]
            ]
            bind(self.summary, "setText", self.canvas.selected + tr("   ·   双击定位    "))
        t.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, data in enumerate(row):
                item = QTableWidgetItem(data)
                if j == 0:
                    item.setForeground(ink(TEAL if data != tr("未通过") else "#ff957c"))
                    if data == tr("通过"):
                        item.setIcon(icon("check", TEAL, 14))
                if self.bmode == "check" and j == 2:
                    item.setFont(font(12, True))
                    item.setForeground(ink(DIM))
                t.setItem(i, j, item)
        t.scrollToTop()

    def bottom_mode(self, k):
        self.bmode = k
        for key, b in self.btabs.items():
            b.setChecked(key == k)
        self.populate()
        if self.table.isHidden():
            self.toggle_bottom()

    def toggle_bottom(self):
        if self.canvas.mode == "mask":
            self.review.toggle()
            return
        show = self.table.isHidden()
        self.table.setVisible(show)
        self.collapse.setIcon(icon("down" if show else "up", DIM))

    def toggle_sides(self):
        on = self.left.isHidden()
        self.left.setVisible(on)
        self.right.setVisible(on)

    def make_status(self):
        w, layout = pane(False, 12, (14, 0, 14, 0), "status")
        w.setFixedHeight(29)
        self.hint = label(tr("选择"), TEAL, 12)
        self.active = label("", TEXT, 12)
        self.coords = label("", DIM, 12, True)
        self.scale = label("", DIM, 12, True)
        layout.addWidget(self.hint)
        layout.addWidget(line(True))
        layout.addWidget(self.active)
        self.notice = label("", DIM, 12)
        self.notice.setMinimumWidth(40)
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.notice, 1)
        layout.addWidget(self.coords)
        layout.addWidget(line(True))
        layout.addWidget(self.scale)
        return w

    def choose_tool(self, k):
        if self.in_structure():
            return
        if k == "measure" and self.canvas.mode == "graph":
            self.mode("layout")
            if self.canvas.mode != "layout":
                return
        if k in ("add", "connect") and self.canvas.mode != "graph":
            self.mode("graph")
        self.message("")
        self.canvas.set_tool(k)
        bind(
            self.hint,
            "setText",
            {
                "pick": tr("选择"),
                "add": tr("单击网格添加节点"),
                "connect": tr("依次选择两个节点"),
                "measure": tr("测距   ·   点选起点和终点"),
                "pan": tr("平移"),
            }[k],
        )
        for name, b in self.tools.items():
            b.setChecked(k == name)
        self.canvas.setFocus()

    def scale_text(self):
        bind(
            self.scale,
            "setText",
            (
                f"{1 / self.canvas.xf().m11():.2f} µm/px"
                if self.canvas.mode != "graph"
                else tr("拓扑视图")
            ),
        )

    def save_picture(self):
        target, _ = QFileDialog.getSaveFileName(
            self,
            tr("导出当前视图"),
            str(Path.home() / (self.editor.doc.project.document["name"] + ".png")),
            "PNG (*.png)",
        )
        if not target:
            return
        if self.in_structure():
            ok = self.structure.scene is not None and self.structure.viewport.save_png(target)
        else:
            ok = self.canvas.grab().save(target, "PNG")
        if not ok:
            QMessageBox.warning(self, tr("导出失败"), tr("无法写入所选位置。"))


def create(*, safe_mode=False):
    app = QApplication.instance() or QApplication([sys.argv[0]])
    if not isinstance(app, QApplication):
        raise RuntimeError("EDA-Q desktop requires a QApplication")
    app.setStyle("Fusion")
    app.setFont(font())
    from ._preferences import initialize

    initialize(app, safe_mode=safe_mode)
    return app, Window()
