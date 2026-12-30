"""Review coordinates and drawing. Full geometry is always kept in assembly µm."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QTransform

from ._canvas import Camera, pen, tag
from ._colors import ink
from ._i18n import local_labels, tr
from ._overview import Overview
from ._theme import DIES

LAYER_STYLE = local_labels(
    {
        "base_metal": ("基础金属", "#62d5ce"),
        "junction": ("约瑟夫森结", "#ffca62"),
        "patch": ("补丁", "#db99f3"),
        "ubm": ("凸点下金属", "#ae93ff"),
        "bump": ("铟柱", "#ffe296"),
        "other": ("附加层", "#c9daef"),
    }
)


def style(layer):
    label, color = LAYER_STYLE.get(layer["semantic"], LAYER_STYLE["other"])
    if layer["die"] == "carrier":
        color = {"base_metal": "#61a8f5", "ubm": "#f286ac", "bump": "#ffae6b"}.get(
            layer["semantic"], color
        )
    if layer["polarity"] == "negative":
        label = tr("负片间隙") if layer["semantic"] == "base_metal" else label + tr(" · 负")
    return label, color


def rect_of(issue):
    x0, y0, x1, y1 = issue["bbox"]
    return QRectF(x0, y0, x1 - x0, y1 - y0)


class MaskScene:
    def __init__(self, report, paths):
        self.report = report
        self.layers = report["layers"]
        self.paths = paths
        extent = QRectF()
        for exact, _ in paths:
            for box, _ in exact:
                extent = extent.united(box)
        self.cache = Overview(extent)
        self.visible = set(range(len(self.layers)))
        self.frame = "assembly"
        self.format = "oas"
        self.marker = None
        self.highlight = None

    @property
    def sign(self):
        die = self.report["dies"].get(self.frame)
        return -1 if die and die["mirror_x"] else 1

    def included(self, die):
        return self.frame == "assembly" or self.frame == die

    def convert(self, point):
        return QPointF(point.x() * self.sign, point.y())

    def switch(self, canvas, frame):
        camera = canvas.cameras["mask"]
        original = self.convert(camera.center)
        self.frame = frame
        camera.center = self.convert(original)
        canvas.measure = []
        canvas.preview_point = None
        canvas.hover = None
        canvas.changed()

    def focus(self, canvas, bounds, padding=1.6):
        span = max(55, padding * max(bounds.width(), bounds.height()))
        canvas.cameras["mask"] = Camera(self.convert(bounds.center()), span)
        canvas.changed()

    def draw(self, canvas, p, t):
        transform = QTransform(t)
        transform.scale(self.sign, 1)
        viewport = transform.inverted()[0].mapRect(QRectF(canvas.rect()))
        level = int(t.m11() < 0.1)
        p.save()
        p.setTransform(transform)
        for die, entry in self.report["dies"].items():
            if self.included(die):
                w, h = (x * 1e6 for x in entry["size_m"])
                p.setPen(pen("#57728b", 1, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(-w / 2, -h / 2, w, h))
        if t.m11() * max(self.cache.bounds.width(), self.cache.bounds.height()) < 2700:
            key = (self.frame, self.format, frozenset(self.visible))
            self.cache.draw(p, key, lambda painter, r: self._geometry(painter, r, 1, True))
        else:
            self._geometry(p, viewport, level, False)
        p.restore()
        if self.marker and "bbox" in self.marker and self.included(self.marker["die"]):
            r = transform.mapRect(rect_of(self.marker)).adjusted(-5, -5, 5, 5)
            p.setPen(pen("#ff9276", 1.8, Qt.PenStyle.DashLine))
            p.setBrush(ink("#22ff795e"))
            p.drawRect(r)
            for pt in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
                p.fillRect(QRectF(pt.x() - 3, pt.y() - 3, 6, 6), ink("#ff9776"))
            if r.intersects(QRectF(canvas.rect())):
                tag(
                    p,
                    QPointF(r.center().x(), max(41, r.top() - 21)),
                    self.marker["rule"],
                    "#ffd3bd",
                    "#532f32",
                )
        elif canvas.labels and self.highlight in canvas.items:
            name = self.highlight
            if self.included(canvas.items[name]["chip"]):
                r = transform.mapRect(canvas.bounds[name]).adjusted(-4, -4, 4, 4)
                p.setPen(pen("#f4cd75", 1.5, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(r)
                tag(p, r.center() + QPointF(0, -r.height() / 2 - 16), name, "#ffe49b")
        if canvas.grid:
            canvas.ruler(p, t)
        text = tr("装配坐标") if self.frame == "assembly" else DIES[self.frame] + tr("掩膜")
        if self.sign < 0:
            text += tr("  ·  X 镜像")
        tag(p, QPointF(151, 42), text + "   /   " + self.format.upper(), "#a6d9ed")

    def _geometry(self, p, viewport, level, cached):
        for overlay in (False, True):
            for i, layer in enumerate(self.layers):
                if i not in self.visible or not self.included(layer["die"]):
                    continue
                idx = layer["paths"].get("xor" if overlay else self.format)
                if idx is None:
                    continue
                color = ink("#ff694f" if overlay else style(layer)[1])
                p.setPen(pen(color, 3 if overlay else 1.45 if cached else 0.7))
                color.setAlpha(148 if overlay else 75)
                p.setBrush(color)
                for box, path in self.paths[idx][level]:
                    if box.intersects(viewport):
                        p.drawPath(path)
