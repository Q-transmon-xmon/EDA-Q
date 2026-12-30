"""Visual vocabulary shared by native controls and the CAD viewport."""

import functools

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ._colors import color as themed
from ._colors import style_widget
from ._i18n import bind, local_labels

TEAL = "#54dece"
DIM = "#90a2b8"
TEXT = "#dce5f0"
ROLES = local_labels(
    {
        "qubit": ("量子比特", "#56e3c7", "island"),
        "coupler": ("耦合器", "#bc9afa", "bridge"),
        "drive": ("XY 控制线", "#509cff", "route"),
        "resonator": ("读取谐振腔", "#f5b85e", "wave"),
        "qubit_flux": ("量子比特 Z 线", "#64c9eb", "route"),
        "coupler_flux": ("耦合器 Z 线", "#ce86b2", "route"),
        "feedline": ("读取总线", "#ec799c", "route"),
    }
)
DIES = local_labels({"quantum": "量子芯片", "carrier": "载片"})
SYMBOLS = {
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
    "moon": '<path d="M20.5 14A9 9 0 0110 3.5a9 9 0 1010.5 10.5Z"/>',
    "new": '<path d="M5 3h10l4 4v14H5z M12 9v8m-4-4h8"/>',
    "save": '<path d="M4 3h13l4 4v14H4z M8 3v7h8V3M8 21v-7h9v7"/>',
    "undo": '<path d="M8 4L3 9l5 5M3 9h11c8 0 8 11 0 11H9"/>',
    "redo": '<path d="M16 4l5 5-5 5M21 9H10c-8 0-8 11 0 11h5"/>',
    "add": '<circle cx="12" cy="12" r="9"/><path d="M12 7v10M7 12h10"/>',
    "delete": '<path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/>',
    "run": '<path d="M6 3l14 9-14 9z"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "edit": '<path d="M4 16L16 4l4 4L8 20l-5 1zM13 7l4 4"/>',
    "export": '<path d="M12 16V3m-5 5l5-5 5 5M3 15v6h18v-6"/>',
    "logo": '<path d="M4 5h15v14H4z M4 5l15 14" stroke-width="2.4"/><g fill="#0e1721"><circle cx="4" cy="5" r="3"/><circle cx="19" cy="5" r="3"/><circle cx="4" cy="19" r="3"/><circle cx="19" cy="19" r="3"/></g>',
    "chip": '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M8 2v3m4-3v3m4-3v3M8 19v3m4-3v3m4-3v3M2 8h3m-3 4h3m-3 4h3m14-8h3m-3 4h3m-3 4h3"/><rect x="9" y="9" width="6" height="6"/>',
    "island": '<rect x="4" y="4" width="16" height="6" rx="1"/><rect x="4" y="14" width="16" height="6" rx="1"/>',
    "bridge": '<path d="M3 6v12h3V6zM18 6v12h3V6zM6 12h12"/>',
    "route": '<circle cx="4" cy="17" r="2"/><circle cx="20" cy="6" r="2"/><path d="M6 17h3l5-11h4"/>',
    "wave": '<path d="M2 19h2V7a2.5 2.5 0 015 0v10a2.5 2.5 0 005 0V7a2.5 2.5 0 015 0v12h3"/>',
    "graph": '<rect x="3" y="3" width="5" height="5" rx="1"/><rect x="16" y="16" width="5" height="5" rx="1"/><rect x="3" y="16" width="5" height="5" rx="1"/><rect x="16" y="3" width="5" height="5" rx="1"/><path d="M5.5 8v8M18.5 8v8M8 5.5h8M8 18.5h8"/>',
    "layers": '<path d="M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5"/>',
    "fit": '<path d="M8 3H3v5M16 3h5v5M3 16v5h5M16 21h5v-5"/><rect x="7" y="7" width="10" height="10" rx="1"/>',
    "center": '<circle cx="12" cy="12" r="7.5"/><circle cx="12" cy="12" r="2"/><path d="M12 1v5m0 12v5M1 12h5m12 0h5"/>',
    "zoom": '<circle cx="10" cy="10" r="6.6"/><path d="M15 15l6 6"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
    "arrow": '<path d="M5 3l14 9-7 1 4 7-3 1-4-7-4 5z"/>',
    "hand": '<path d="M6 11V5a1.6 1.6 0 013.2 0v6-8a1.6 1.6 0 013.2 0v8-7a1.6 1.6 0 013.2 0v7-5a1.6 1.6 0 013.2 0v8c0 10-11 8-13 4L2 12q-1-4 4-1z"/>',
    "ruler": '<path d="M2 16L16 2l6 6L8 22zM6 12l2 2M9 9l3 3M12 6l2 2"/>',
    "grid": '<path d="M3 8h18M3 16h18M8 3v18m8 0V3"/>',
    "labels": '<path d="M4 7V4h16v3M12 4v16m-4 0h8"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "back": '<path d="M10 5l-7 7 7 7M4 12h16"/>',
    "right": '<path d="M8 5l7 7-7 7"/>',
    "focus": '<path d="M2 4h20v16H2zM7 4v16M17 4v16"/>',
    "link": '<path d="M10 8l3-3a5 5 0 017 7l-3 3M7 9l-3 3a5 5 0 007 7l3-3M8 16l8-8"/>',
    "home": '<path d="M3 6h7l2 3h9v11H3zM3 6V4h8l2 2h7"/>',
    "eye": '<path d="M2 12q10-15 20 0-10 15-20 0z"/><circle cx="12" cy="12" r="3"/>',
    "hidden": '<path d="M3 3l18 18M2 12q10-15 20 0-10 15-20 0z"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 116 0q0 2-3 3v1.5M12 17v.1"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7v.1"/>',
    "photo": '<path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="4"/>',
}


def font(size=13, mono=False, bold=False):
    f = QFont("Cascadia Mono" if mono else "Microsoft YaHei UI")
    f.setPixelSize(size)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if bold:
        f.setWeight(QFont.Weight.DemiBold)
    return f


def icon(key, color=TEXT, sz=18):
    return _icon(key, themed(color), sz)


@functools.lru_cache(256)
def _icon(key, color, sz):
    raw = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{SYMBOLS[key]}</svg>'
    pm = QPixmap(2 * sz, 2 * sz)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(raw.encode()).render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def pane(vertical=False, gap=0, margin=(0, 0, 0, 0), name=""):
    w = QWidget()
    w.setObjectName(name)
    layout = (QVBoxLayout if vertical else QHBoxLayout)(w)
    layout.setContentsMargins(*margin)
    layout.setSpacing(gap)
    return w, layout


def label(txt, color=TEXT, sz=13, mono=False, bold=False):
    x = QLabel()
    x.setTextFormat(Qt.TextFormat.PlainText)
    bind(x, "setText", txt)
    style_widget(x, f"color:{color}; background:transparent; border:0;")
    x.setFont(font(sz, mono, bold))
    return x


def glyph(key, color=TEXT, sz=17):
    w = QLabel()
    w.setProperty("edaqGlyph", [key, color, sz])
    w.setPixmap(icon(key, color, sz).pixmap(QSize(sz, sz), w.devicePixelRatioF()))
    w.setFixedSize(sz, sz)
    style_widget(w, "background:transparent;border:0")
    return w


def tool(symbol, txt, tip, fn, check=False, color=TEXT):
    b = QToolButton()
    if symbol:
        b.setProperty("edaqSymbol", [symbol, color])
        b.setIcon(icon(symbol, color))
    b.setIconSize(QSize(17, 17))
    if txt:
        b.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if symbol
            else Qt.ToolButtonStyle.ToolButtonTextOnly
        )
        bind(b, "setText", (" " if symbol else "") + txt)
    b.setCheckable(check)
    bind(b, "setToolTip", tip)
    bind(b, "setAccessibleName", txt or tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(fn)
    b.setFixedHeight(30)
    return b


def line(vertical=False):
    w = QWidget()
    style_widget(w, "background:#2c3745;")
    if vertical:
        w.setFixedSize(1, 18)
    else:
        w.setFixedHeight(1)
    return w


STYLE = """
QWidget {color:#dae4ef; background:#171d27;}
QWidget#header{background:#111722;}
QWidget#band {background:#1d2531;}
QWidget#status {background:#111822;}
QWidget#left {border-right:1px solid #2b3645;}
QWidget#right {border-left:1px solid #2b3645;}
QWidget#section{background:#1d2531;}
QWidget#bar{background:#131b26;}
QToolButton{border:1px solid transparent; background:transparent; color:#cfdae8;padding:2px 6px;border-radius:4px;}
QToolButton:hover{background:#2b3849;color:white}
QToolButton:checked{color:#75f2dd;background:#183d40;border-color:#295354;}
QToolButton#tab {color:#a6b6c9; padding:3px 12px; border:none;border-radius:0;border-bottom:2px solid transparent;}
QToolButton#tab:checked{color:#71e5d6;border-bottom-color:#51daca;background:#1a2d38;}
QToolButton#value{color:#80e4d7;background:#1b333a;border:1px solid #275156;border-radius:4px}
QToolButton#value:hover{background:#295256;}
QToolButton#link{border:none;border-radius:3px;padding:2px 5px;text-align:left;}
QLineEdit {color:#e2ebf6; border:1px solid #344152; background:#111923; border-radius:4px; padding:5px 8px;selection-background-color:#205650;}
QLineEdit:focus{border-color:#4cc8b8}
QTreeWidget,QTableWidget,QTreeView,QTableView {background:#171d27; border:none;outline:none;selection-color:#effffe;selection-background-color:#214645;alternate-background-color:#1b222d;}
QTreeView::item {height:27px;border:none;padding:0px 3px;}
QTreeView::item:hover,QTableView::item:hover {background:#253344}
QTreeView::item:selected,QTableView::item:selected {background:#204242;color:#dafff9}
QHeaderView::section {background:#1d2632;color:#94a8c1;border:none;border-right:1px solid #303a47; padding:4px 10px;}
QTableView::item {padding:2px 10px;border-bottom:1px solid #222b37;}
QScrollArea {border:none;}
QScrollBar:vertical{background:transparent;width:9px;}
QScrollBar:horizontal{background:transparent;height:9px;}
QScrollBar::handle{background:#3b495b;border-radius:3px;min-height:25px;min-width:25px;}
QScrollBar::add-line,QScrollBar::sub-line{height:0px;width:0px;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QToolTip{background:#273240;color:white;border:1px solid #506275;padding:4px;}
QMenu {background:#212b39;border:1px solid #495364;padding:4px;}
QMenu::item{padding:6px 27px 6px 12px}
QMenu::item:selected{background:#27514e;}
QMenu::separator{height:1px;background:#374457;margin:4px;}
QPushButton{background:#25484c;border:1px solid #346460;border-radius:4px;padding:5px 18px;}
QPushButton:hover{background:#2e605f;}
"""

STYLE += """
QMainWindow::separator {background:#303946;width:3px;height:3px}
QMainWindow::separator:hover {background:#4eabac}
QDockWidget::title{background:#1d2531;color:#c9d6e4;padding:7px 11px;}
QPushButton:disabled,QToolButton:disabled{color:#718093;}
QComboBox,QAbstractSpinBox {background:#101a25;border:1px solid #394556;border-radius:3px;min-height:28px;padding-left:6px}
QDialog QLabel {background:transparent;}
QToolBar {background:#1d2531;border:none;spacing:3px;padding:4px}
QMenuBar {background:#111722; padding:3px}
QMenuBar::item {padding:5px 10px;}
QMenuBar::item:selected {background:#263849;}
QToolButton#run{background:#47cfb5;color:#0a2428;padding:3px 10px;font-weight:600;}
QToolButton#run:hover{background:#75e2cc;}
QToolButton#run:disabled,QToolButton#value:disabled{background:#1d2935;color:#7c90a7;border:1px solid #2b3948;}
QStatusBar::item{border:none;}
"""
