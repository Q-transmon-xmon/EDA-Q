"""Per-workspace presentation settings for the native workbench."""

import json
import os
import re
import shutil
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryFile

from PySide6.QtCore import QLibraryInfo, QSettings, QSize, Qt, QTranslator, qVersion
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QKeySequenceEdit,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import _colors, _i18n
from ._i18n import bind, menu, retranslate, tr
from ._recovery import desktop_dir
from ._theme import DIES, DIM, ROLES, TEAL, icon
from ._workspace import Workspace, fit_screen  # noqa: F401


def _settings():
    return QSettings(str(desktop_dir() / "preferences.ini"), QSettings.Format.IniFormat)


def _language(app, language):
    _i18n.language = language
    previous = getattr(app, "_desktop_translator", None)
    if previous:
        app.removeTranslator(previous)
        previous.deleteLater()
        app._desktop_translator = None
    if language == "zh":
        translator = QTranslator(app)
        folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if translator.load("qtbase_zh_CN", folder):
            app.installTranslator(translator)
            app._desktop_translator = translator


def initialize(app, safe_mode=False):
    from ._runtime_lock import RuntimeLock

    if not getattr(app, "_runtime_lease", None):
        guard = RuntimeLock(Path(sys.executable).parent).acquire()
        app._runtime_lease = guard
        app.aboutToQuit.connect(guard.close)
    settings = _settings()
    app.setProperty("edaqSafeMode", safe_mode)
    _i18n.keys.clear()
    _language(app, "en" if not safe_mode and settings.value("language") == "en" else "zh")
    _colors.theme = "light" if not safe_mode and settings.value("theme") == "light" else "dark"
    _colors.apply_palette(app)


def _shortcuts(commands, changes):
    """Validate a complete set before mutating any action. Reserve canvas keys."""
    if not isinstance(changes, dict) or not changes.keys() <= commands.keys():
        raise ValueError(tr("无效的快捷键设置"))
    result: dict[str, str] = {}
    for key, action in commands.items():
        if not isinstance(action, QAction):
            continue
        raw = changes.get(key, key)
        if not isinstance(raw, str):
            raise ValueError(tr("无效的快捷键设置"))
        seq = QKeySequence(raw)
        value = seq.toString()
        if (
            seq.count() != 1
            or not value
            or not (
                value.startswith(("Ctrl+", "Alt+", "Meta+"))
                or re.fullmatch(r"(?:Shift\+)?F[0-9]+", value)
            )
        ):
            raise ValueError(tr("请使用组合键或功能键。画布单键已保留。"))
        if value in result.values():
            raise ValueError(tr("快捷键重复 · {}", value))
        result[key] = value
    return result


def diagnostics(w):
    def installed(package):
        try:
            return version(package)
        except PackageNotFoundError:
            return tr("未检测到")

    folder = desktop_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryFile(dir=folder):
            writable = tr("可写")
    except OSError as exc:
        writable = str(exc)
    lines = [
        f"EDA-Q    {installed('edaq')}",
        f"Python    {sys.version.split()[0]}    {sys.executable}",
        f"Qt    {qVersion()}    {QApplication.platformName()}",
        tr("用户目录    {}    {}", folder, writable),
    ]
    for screen in QApplication.screens():
        area = screen.availableGeometry()
        lines.append(
            f"{screen.name()}    {area.width()} × {area.height()}    {screen.devicePixelRatio():.0%}"
        )
    lines += ["", tr("桌面依赖")]
    for package in ("PySide6-Essentials", "shapely", "gdstk", "klayout", "numpy"):
        lines.append(f"{package}    {installed(package)}")
    lines += ["", tr("可选工具 · 检查路径和软件包，未验证求解器许可")]
    pdk = w.editor.pdk_path or os.getenv("EDAQ_QFOUNDRY_PDK", "")
    try:
        command = json.loads(os.getenv("EDAQ_AGENT_PALACE_COMMAND_JSON", '["palace"]'))
        palace = (
            shutil.which(command[0])
            if isinstance(command, list) and command and isinstance(command[0], str)
            else None
        )
    except ValueError:
        palace = None
    ansys = shutil.which("ansysedt") or next(
        (
            str(Path(v) / "ansysedt.exe")
            for k, v in os.environ.items()
            if k.startswith("ANSYSEM_ROOT") and (Path(v) / "ansysedt.exe").is_file()
        ),
        None,
    )
    for key, path in (
        ("KLayout", w.editor.klayout),
        ("COMSOL", shutil.which("comsol")),
        ("Palace", palace),
        ("Ansys", ansys),
    ):
        lines.append(f"{key}    {path if path and Path(path).is_file() else tr('未检测到')}")
    lines.append(
        f"QFoundry    {pdk if pdk and (Path(pdk)/'qfoundry').is_dir() else tr('未指定有效目录')}"
    )
    for package in ("kqcircuits", "ansys-aedt-core", "MPh", "gmsh"):
        lines.append(f"{package}    {installed(package)}")
    return "\n".join(lines)


def _glyphs(root):
    for item in root.findChildren(QLabel):
        if item.property("edaqGlyph"):
            key, color, size = item.property("edaqGlyph")
            item.setPixmap(
                icon(key, color, size).pixmap(QSize(size, size), item.devicePixelRatioF())
            )


class Preferences:
    def __init__(self, w):
        self.w = w
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        self.app = app
        self.settings = _settings()
        self.choices = {}
        m = menu(w.menuBar(), tr("设置与外观"))
        for key, title, choices, current in (
            ("language", tr("界面语言"), [("zh", "简体中文"), ("en", "English")], _i18n.language),
            ("theme", tr("主题"), [("dark", tr("深色")), ("light", tr("浅色"))], _colors.theme),
        ):
            group = QActionGroup(m)
            sub = menu(m, title)
            for value, text in choices:
                a = sub.addAction(text)
                bind(a, "setText", text)
                group.addAction(a)
                a.setCheckable(True)
                a.setChecked(value == current)
                a.triggered.connect(lambda _, k=key, v=value: self.change(k, v))
                self.choices[key, value] = a
        m.addSeparator()
        for name, fn in (
            (tr("快捷键…"), self.edit_keys),
            (tr("重置侧栏布局"), lambda: self.workspace.reset()),
            (tr("环境诊断…"), self.diagnose),
            (tr("恢复未保存的工程…"), lambda: w.editor.recovery.prompt(w.editor)),
        ):
            a = m.addAction(name)
            bind(a, "setText", name)
            a.triggered.connect(fn)

    def toggle_language(self):
        self.change("language", "en" if _i18n.language == "zh" else "zh")

    def toggle_theme(self):
        self.change("theme", "light" if _colors.theme == "dark" else "dark")

    def sync_buttons(self):
        language = self.w.language_button
        language.setText("EN" if _i18n.language == "zh" else "中文")
        language.setToolTip("English" if _i18n.language == "zh" else "简体中文")
        language.setAccessibleName(language.toolTip())
        theme = self.w.theme_button
        dark = _colors.theme == "dark"
        theme.setIcon(icon("sun" if dark else "moon", TEAL))
        theme.setToolTip(tr("切换至浅色") if dark else tr("切换至深色"))
        theme.setAccessibleName(theme.toolTip())

    def ready(self):
        try:
            self.set_keys(
                (
                    json.loads(self.settings.value("keys", "{}"))
                    if not self.app.property("edaqSafeMode")
                    else {}
                ),
                persist=False,
            )
        except (ValueError, TypeError):
            self.set_keys({}, persist=False)
        self.workspace = Workspace(self.w, self.settings, _glyphs)

    def screen_removed(self, *_):
        self.workspace.adjust()

    def write(self, key, value):
        self.settings.setValue(key, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.w.message(tr("无法保存偏好设置，本次更改仅在当前会话生效。"), True)

    def change(self, key, value):
        w = self.w
        self.choices[key, value].setChecked(True)
        w.setUpdatesEnabled(False)
        try:
            if key == "language":
                _language(self.app, value)
            else:
                _colors.theme = value
                _colors.apply_palette(self.app)
                self.recolor()
            retranslate(w)
            self.sync_buttons()
            self.refresh_views()
            self.write(key, value)
        finally:
            w.setUpdatesEnabled(True)

    def recolor(self):
        w = self.w
        for widget in w.findChildren(QWidget):
            if hasattr(widget, "_theme_css"):
                widget.setStyleSheet(_colors.stylesheet(widget._theme_css))
            if widget.property("edaqSymbol"):
                widget.setIcon(icon(*widget.property("edaqSymbol")))
        _glyphs(w)
        w.setWindowIcon(icon("logo", TEAL, 32))
        w.search_icon.setIcon(icon("zoom", DIM))
        for pane in (w, w.review):
            pane.collapse.setIcon(icon("up" if pane.table.isHidden() else "down", DIM))

    def refresh_views(self):
        w = self.w
        for die, item in w.dies.items():
            item.setText(0, DIES[die])
            item.setIcon(0, icon("chip" if die == "quantum" else "layers", DIM))
        for role, group in w.branches.items():
            title, color, symbol = ROLES[role]
            group.setText(0, f"{title}   {group.childCount()}")
            group.setIcon(0, icon(symbol, color))
            for i in range(group.childCount()):
                group.child(i).setIcon(0, icon(symbol, color, 14))
        w.sync_eyes()
        model = w.review.model
        model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(model.headers) - 1)
        w.review.table.viewport().update()
        w.editor.title()
        w.scale_text()
        w.run_stack.setFixedWidth(
            max(112, w.build_button.sizeHint().width(), w.stop_button.sizeHint().width())
        )
        scroll = w.table.verticalScrollBar()
        top = scroll.value()
        w.populate()
        scroll.setValue(top)
        w.canvas.update()
        w.structure.refresh_theme()
        if hasattr(w, "reference_study"):
            w.reference_study.refresh()
        if w.editor.study:
            w.editor.study.update()

    def set_keys(self, changes, persist=True):
        mapping = _shortcuts(self.w.commands, changes)
        for key, value in mapping.items():
            self.w.commands[key].setShortcut(QKeySequence(value))
        _i18n.keys.clear()
        _i18n.keys.update({k: v for k, v in mapping.items() if k != v})
        if persist or _i18n.keys:
            retranslate(self.w)
        if persist:
            self.write("keys", json.dumps(_i18n.keys))

    def edit_keys(self):
        dialog = QDialog(self.w)
        dialog.setWindowTitle(tr("快捷键…"))
        dialog.resize(485, 535)
        layout = QVBoxLayout(dialog)
        panel = QWidget()
        form = QFormLayout(panel)
        fields = {}
        for key, a in self.w.commands.items():
            if isinstance(a, QAction):
                box = QKeySequenceEdit(a.shortcut())
                box.setMaximumSequenceLength(1)
                form.addRow(a.text(), box)
                fields[key] = box
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(panel)
        layout.addWidget(area)
        standard = QDialogButtonBox.StandardButton
        buttons = QDialogButtonBox(standard.Ok | standard.Cancel | standard.RestoreDefaults)

        def apply():
            try:
                self.set_keys({k: box.keySequence().toString() for k, box in fields.items()})
            except ValueError as exc:
                QMessageBox.warning(dialog, "EDA-Q", str(exc))
                return
            dialog.accept()

        def reset():
            for key, box in fields.items():
                box.setKeySequence(QKeySequence(key))

        buttons.button(standard.RestoreDefaults).clicked.connect(reset)
        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    def diagnose(self):
        dialog = QDialog(self.w)
        dialog.setWindowTitle(tr("环境诊断…"))
        dialog.resize(620, 510)
        layout = QVBoxLayout(dialog)
        report = QPlainTextEdit()
        report.setReadOnly(True)
        report.setPlainText(diagnostics(self.w))
        layout.addWidget(report)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = buttons.addButton(tr("复制报告"), QDialogButtonBox.ButtonRole.ActionRole)
        copy.clicked.connect(lambda: self.app.clipboard().setText(report.toPlainText()))
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from ._journal import log_dir

        logs = buttons.addButton(tr("打开日志目录"), QDialogButtonBox.ButtonRole.ActionRole)

        def open_logs():
            try:
                folder = log_dir()
                folder.mkdir(parents=True, exist_ok=True)
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
            except OSError as exc:
                QMessageBox.warning(dialog, "EDA-Q", str(exc))

        logs.clicked.connect(open_logs)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()
