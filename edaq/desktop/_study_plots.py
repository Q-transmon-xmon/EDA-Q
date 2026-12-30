"""Small CPU-rendered plots for the native component study window."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import QWidget

from ._canvas import pen
from ._colors import ink
from ._i18n import bind, tr
from ._theme import DIM, TEAL, TEXT, font

AMBER = "#ffbf69"
BLUE = "#80b7ff"
PAPER = "#0e1621"


def _background(widget, title):
    p = QPainter(widget)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(widget.rect(), ink(PAPER))
    p.setFont(font(13, False, True))
    p.setPen(ink(TEXT))
    p.drawText(16, 24, title)
    return p


def _path(item):
    path = QPainterPath()
    for poly in item["geometry"]:
        for ring in poly:
            path.addPolygon(QPolygonF([QPointF(x, -y) for x, y in ring]))
            path.closeSubpath()
    return path


class IslandView(QWidget):
    """The dashed envelope is only drawn from a rebuilt candidate's real polygons."""

    def __init__(self, item):
        super().__init__()
        self.original = _path(item)
        self.proposed = QPainterPath()
        self.setMinimumSize(225, 155)

    def preview(self, item=None):
        self.proposed = _path(item) if item else QPainterPath()
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = _background(self, tr("基础金属"))
        bounds = self.original.boundingRect().united(self.proposed.boundingRect())
        if bounds.isEmpty():
            p.end()
            return
        w, h = self.width(), self.height()
        scale = min((w - 50) / bounds.width(), (h - 78) / bounds.height())
        for x in range(w // 2 % 16, w, 16):
            for y in range(h // 2 % 16 + 30, h - 28, 16):
                p.fillRect(x, y, 1, 1, ink("#304055"))
        p.save()
        p.translate(w / 2, h / 2 + 2)
        p.scale(scale, scale)
        p.translate(-bounds.center())
        p.setPen(pen(TEAL, 1.2))
        p.setBrush(ink("#1d5657"))
        p.drawPath(self.original)
        if not self.proposed.isEmpty():
            p.setPen(pen(AMBER, 1.6, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(self.proposed)
        p.restore()
        p.setFont(font(12))
        p.setPen(ink(TEAL))
        p.drawText(16, h - 12, tr("原版"))
        if not self.proposed.isEmpty():
            p.setPen(ink(AMBER))
            p.drawText(64, h - 12, tr("候选轮廓"))
        p.setPen(ink(DIM))
        p.setFont(font(12, True))
        p.drawText(
            QRectF(4, 6, w - 18, 24),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{bounds.width():.2f} µm",
        )
        p.end()


class Trace(QWidget):
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.points = []
        self.selected = 0
        self.hits = []
        self.goal = 0.0
        self.tol = 0.0
        self.setMinimumSize(305, 155)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        bind(self, "setToolTip", tr("单击采样点，在下表中查看该候选"))

    def mousePressEvent(self, event):  # noqa: N802
        for i, xy in enumerate(self.hits):
            if (xy - event.position()).manhattanLength() < 15:
                self.picked.emit(i)
                return

    def paintEvent(self, event):  # noqa: N802
        p = _background(self, tr("频率轨迹    /    GHz"))
        w, h = self.width(), self.height()
        self.hits = []
        if not self.points:
            p.setFont(font(13))
            p.setPen(ink(DIM))
            p.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, tr("运行能谱或调优后查看目标与样本")
            )
            p.end()
            return
        p.setFont(font(12, True))
        p.setPen(ink(AMBER))
        p.drawText(
            QRectF(0, 6, w - 16, 24),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"f*  {self.goal:.4f}",
        )
        lo = min(*self.points, self.goal - self.tol)
        hi = max(*self.points, self.goal + self.tol)
        pad = max((hi - lo) * 0.14, 0.0001)
        hi += pad
        lo -= pad
        left, right, top, bottom = 65, w - 23, 46, h - 31

        def y(v):
            return bottom - (v - lo) / (hi - lo) * (bottom - top)

        for i in range(4):
            v = lo + i * (hi - lo) / 3
            p.setPen(pen("#283545"))
            p.drawLine(QPointF(left, y(v)), QPointF(right, y(v)))
            p.setPen(ink(DIM))
            p.drawText(10, round(y(v)) + 4, f"{v:.4f}")
        p.fillRect(
            QRectF(
                left,
                y(self.goal + self.tol),
                right - left,
                max(2, y(self.goal - self.tol) - y(self.goal + self.tol)),
            ),
            ink("#394033"),
        )
        p.setPen(pen(AMBER, 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(left, y(self.goal)), QPointF(right, y(self.goal)))
        n = len(self.points)
        self.hits = [
            QPointF((left + right) / 2 if n == 1 else left + (right - left) * i / (n - 1), y(v))
            for i, v in enumerate(self.points)
        ]
        p.setPen(pen(TEAL, 1.8))
        p.drawPolyline(QPolygonF(self.hits))
        for i, xy in enumerate(self.hits):
            color = BLUE if i == 0 else TEAL
            p.setPen(pen(color, 2))
            p.setBrush(ink(PAPER if i != self.selected else color))
            p.drawEllipse(xy, 3.5, 3.5)
            if i == self.selected:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(pen(TEXT))
                p.drawEllipse(xy, 7, 7)
            if i % max(1, round(n * 40 / (right - left))) == 0:
                p.setPen(ink(DIM))
                p.drawText(round(xy.x()) - 6, h - 10, f"{i:02d}")
        p.end()
