"""Editable topology and read-only physical view. Geometry uses µm."""

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from ._colors import ink
from ._i18n import tr
from ._overview import Overview
from ._theme import DIM, ROLES, TEAL, font


@dataclass
class Camera:
    center: QPointF
    span: float


def pen(c, w=1, style=Qt.PenStyle.SolidLine):
    p = QPen(ink(c), w, style, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setCosmetic(True)
    return p


def tag(p, xy, txt, fg, bg="#111d2a", size=12):
    p.setFont(font(size, True))
    width = p.fontMetrics().horizontalAdvance(txt) + 12
    r = QRectF(xy.x() - width / 2, xy.y() - 10, width, 20)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ink(bg))
    p.drawRoundedRect(r, 3, 3)
    p.setPen(ink(fg))
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)


class Canvas(QWidget):
    picked = Signal(str)
    edited = Signal(str, str, object, str)
    hint = Signal(str)
    status = Signal(str)
    moved = Signal()

    def __init__(self, data):
        super().__init__()
        self.setMinimumSize(310, 200)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.selected = ""
        self.hover = None
        self.mode = "graph"
        self.grab_node = None
        self.anchor = None
        self.cursor_pos = None
        self.tool = "pick"
        self.drag = None
        self.keys = False
        self.preview_point = None
        self.measure = []
        self.grid = self.labels = True
        self.visible = set(ROLES)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.cameras = {"layout": Camera(QPointF(), 13000.0), "graph": Camera(QPointF(), 12300.0)}
        self.masks = None
        self.load_data(data, True)

    def load_data(self, data, reset=False):
        self.data = data
        self.items = data["items"]
        self.grab_node = None
        self.hover = self.anchor = self.cursor_pos = None
        self.measure = []
        if self.selected not in self.items:
            self.selected = next(iter(self.items))
        self.mode = "layout" if data["size"] else "graph"

        # Cache one regular dot grid in lattice coordinates. Transform on the Qt side.
        self.lattice = QPolygonF()
        self.dims = (0, 0)
        self.paths: dict[str, QPainterPath] = {}
        self.overview: dict[str, QPainterPath] = {}
        for name, it in self.items.items():
            for key, store in (("geometry", self.paths), ("overview", self.overview)):
                path = QPainterPath()
                for polygon in it.get(key, []):
                    for loop in polygon:
                        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in loop]))
                        path.closeSubpath()
                store[name] = path
        self.bounds = {n: p.boundingRect() for n, p in self.paths.items()}
        extent = QRectF()
        for box in self.bounds.values():
            extent = extent.united(box)
        self.cache = Overview(extent)
        self.nodepos = {n: QPointF(x * 3000, y * 3000) for n, (x, y) in data["positions"].items()}
        self.edges = {
            n: [target for target in it["links"] if target in self.nodepos]
            for n, it in self.items.items()
            if it["role"] == "coupler"
        }
        if reset:
            self.fit()
        else:
            self.changed()

    def snap(self, pos):
        p = self.scene(pos)
        return [round(p.x() / 3000), round(p.y() / 3000)]

    def xf(self):
        camera = self.cameras[self.mode]
        c, h = camera.center, camera.span
        s = min((self.width() - 56) / h, (self.height() - 27) / h)
        return QTransform(
            s,
            0,
            0,
            -s,
            (self.width() + 33) * 0.5 - c.x() * s,
            (self.height() + 22) * 0.5 + c.y() * s,
        )

    def scene(self, pt):
        return self.xf().inverted()[0].map(pt)

    def changed(self):
        self.update()
        self.moved.emit()

    def center(self, pos):
        self.cameras[self.mode].center = pos
        self.changed()

    def fit(self, all_dies=False):
        if self.mode == "graph":
            xs = [p.x() for p in self.nodepos.values()]
            ys = [p.y() for p in self.nodepos.values()]
            self.cameras["graph"] = Camera(
                QPointF((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2),
                max(7100, max(xs) - min(xs) + 4800, max(ys) - min(ys) + 4800),
            )
        elif self.mode == "mask":
            assert self.masks is not None
            die = self.masks.frame
            w, h = self.data["size"].get(die, self.data["size"]["carrier"])
            self.cameras["mask"] = Camera(QPointF(), max(w, h) * 1.09)
        elif all_dies:
            w, h = self.data["size"]["carrier"]
            height = max(h, w * min(1, (self.height() - 27) / (self.width() - 56)))
            self.cameras["layout"] = Camera(QPointF(), height * 1.1)
        else:
            bounds = QRectF()
            for n, it in self.items.items():
                if it["role"] in ("qubit", "resonator"):
                    bounds = bounds.united(self.bounds[n])
            self.cameras["layout"] = Camera(
                bounds.center(),
                max(5100, max(bounds.width(), bounds.height()) + 2650),
            )
        self.changed()

    def focus_item(self):
        name = self.selected
        if self.mode == "layout" and self.items[name]["role"] not in self.visible:
            self.picked.emit(name)
        b = self.bounds[name]
        if self.mode == "mask":
            from ._mask_scene import rect_of

            assert self.masks is not None
            marker = self.masks.marker
            target = rect_of(marker) if marker and "bbox" in marker else b
            self.masks.focus(self, target)
            return
        if self.mode == "graph":
            self.cameras["graph"] = Camera(self.graph_center(name), 7900)
        else:
            self.cameras["layout"] = Camera(b.center(), max(2250, 1.3 * max(b.width(), b.height())))
        self.changed()

    def graph_center(self, n):
        if n in self.nodepos:
            return self.nodepos[n]
        if n in self.edges:
            a, b = self.edges[n]
            return (self.nodepos[a] + self.nodepos[b]) * 0.5
        return self.bounds[n].center()

    def ruler(self, p, t):
        if self.mode == "graph":
            return
        s = t.m11()
        x0, y0 = t.dx(), t.dy()
        w, h = self.width(), self.height()
        step = next(10**i * k for i in range(-3, 9) for k in (1, 2, 5) if 10**i * k * s >= 70)
        major = step * s
        p.fillRect(0, 0, w, 22, ink("#141e2b"))
        p.fillRect(0, 0, 36, h, ink("#141e2b"))
        p.setFont(font(10, True))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for origin, limit, vert in [(x0, w, False), (y0, h, True)]:
            for i in range(
                math.floor(-origin * 5 / major), math.ceil((limit - origin) * 5 / major)
            ):
                v = round(origin + i * major / 5)
                big = i % 5 == 0
                if v < (30 if vert else 48):
                    continue
                p.setPen(ink("#58677c" if big else "#34455a"))
                if vert:
                    p.drawLine(29 if big else 33, v, 35, v)
                else:
                    p.drawLine(v, 15 if big else 19, v, 21)
                if big:
                    val = step * i / 5000 * (-1 if vert else 1)
                    txt = f"{val + 0:g}"
                    p.setPen(ink("#9bafc4"))
                    if vert:
                        p.save()
                        p.translate(14, v)
                        p.rotate(-90)
                        p.drawText(QRectF(-34, -8, 68, 16), Qt.AlignmentFlag.AlignCenter, txt)
                        p.restore()
                    else:
                        p.drawText(QRectF(v - 30, 0, 60, 15), Qt.AlignmentFlag.AlignCenter, txt)
        p.setPen(ink("#98aabd"))
        p.drawText(QRectF(1, 0, 34, 20), Qt.AlignmentFlag.AlignCenter, "mm")
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = step * s
        x, y = w - 30 - width, h - 27
        p.setPen(pen("#a5bbca", 1.5))
        p.drawLine(QPointF(x, y), QPointF(x + width, y))
        for dx in (0, width):
            p.drawLine(QPointF(x + dx, y - 4), QPointF(x + dx, y + 3))
        p.setFont(font(11, True))
        p.drawText(
            QRectF(x, y - 24, width, 20),
            Qt.AlignmentFlag.AlignCenter,
            (f"{step / 1000:g} mm" if step >= 1000 else f"{step:g} µm"),
        )

    def stage(self, p, t):
        s = t.m11()
        x0, y0 = t.dx(), t.dy()
        if self.grid:
            d = next(k * 10**i * s for i in range(-3, 9) for k in (1, 2, 5) if k * 10**i * s >= 15)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            dims = (math.ceil(self.width() / 15), math.ceil(self.height() / 15))
            if dims != self.dims:
                self.dims = dims
                self.lattice = QPolygonF(
                    [QPointF(x, y) for x in range(dims[0]) for y in range(dims[1])]
                )
            p.setPen(pen("#29384b", 1))
            p.drawPoints(QTransform(d, 0, 0, d, x0 % d, y0 % d).map(self.lattice))
            p.setPen(pen("#1c3142", 1, Qt.PenStyle.DashLine))
            p.drawLine(0, round(y0), self.width(), round(y0))
            p.drawLine(round(x0), 0, round(x0), self.height())
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for die, sz in self.data["size"].items():
            if not any(i["chip"] == die and i["role"] in self.visible for i in self.items.values()):
                continue
            w, h = sz
            border = t.mapRect(QRectF(-w / 2, -h / 2, w, h))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(
                pen("#546579", 1, Qt.PenStyle.DashLine) if die == "quantum" else pen("#66798e", 1.3)
            )
            p.drawRect(border)
        p.save()
        p.setTransform(t)
        visible = t.inverted()[0].mapRect(QRectF(self.rect()))
        if (
            len(self.items) >= 80
            and s * max(self.cache.bounds.width(), self.cache.bounds.height()) < 2700
        ):
            self.cache.draw(
                p,
                frozenset(self.visible),
                lambda painter, rect: self._geometry(painter, rect, 0.01, True),
            )
            for n in (self.hover, self.selected):
                if n is None or n not in self.items or self.items[n]["role"] not in self.visible:
                    continue
                color = (
                    ink("#fff4cd")
                    if n == self.selected
                    else ink(ROLES[self.items[n]["role"]][1]).lighter(127)
                )
                p.setPen(pen(color, 1.25))
                p.setBrush(color)
                p.drawPath(self.overview[n])
        else:
            self._geometry(p, visible, s, False)
        p.restore()
        for n, i in self.items.items():
            if i["role"] not in self.visible:
                continue
            sel = n == self.selected
            box = t.mapRect(self.bounds[n])
            if sel or n == self.hover:
                b = box.adjusted(-6, -6, 6, 6)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(pen("#ffe095" if sel else "#d7edf5", 1.2, Qt.PenStyle.DashLine))
                p.drawRect(b)
                if sel:
                    for a in (b.topLeft(), b.topRight(), b.bottomLeft(), b.bottomRight()):
                        p.fillRect(QRectF(a.x() - 2.5, a.y() - 2.5, 5, 5), ink("#ffe095"))
            if not box.intersects(QRectF(self.rect())):
                continue
            if sel or n == self.hover or (self.labels and i["role"] == "qubit" and s > 0.026):
                anchor = QPointF(box.right() + 24, box.bottom() + 30)
                if i["role"] != "qubit":
                    anchor = QPointF(
                        min(self.width() - 52, max(85, box.center().x())),
                        min(self.height() - 15, max(42, box.top() - 17)),
                    )
                tag(
                    p,
                    anchor,
                    n,
                    "#171e28" if sel else "#cfe5ef",
                    "#ffda86" if sel else "#e5182839",
                    12,
                )
        self.ruler(p, t)
        x, y = 62, self.height() - 30
        for c, tx, ty, a in (("#68c9a1", x, y - 26, "Y"), ("#e67e85", x + 26, y, "X")):
            p.setPen(pen(c, 1.5))
            p.drawLine(x, y, tx, ty)
            p.setFont(font(10, True))
            p.drawText(tx + (3 if a == "X" else -3), ty + (4 if a == "X" else -4), a)
        self.draw_distance(p, t)

    def draw_distance(self, p, t):
        if self.measure:
            a = self.measure[0]
            b = self.measure[1] if len(self.measure) == 2 else self.preview_point or a
            u, v = t.map(a), t.map(b)
            p.setPen(pen("#ffe193", 1.5))
            p.drawLine(u, v)
            p.setBrush(ink("#ffe193"))
            for pt in (u, v):
                p.drawEllipse(pt, 3, 3)
            tag(
                p,
                (u + v) / 2 + QPointF(0, -17),
                f"{math.hypot(a.x() - b.x(), a.y() - b.y()):,.2f} µm",
                "#1c1a14",
                "#ffe193",
            )

    def graph(self, p, t):
        s = t.m11()
        r = max(14, min(42, s * 550))
        sel = self.selected
        if self.grid:
            origin = t.map(QPointF())
            step = 3000 * s
            step *= max(1, math.ceil(14 / step))
            p.setPen(pen("#334859", 2))
            for i in range(math.ceil(self.width() / step)):
                for j in range(math.ceil(self.height() / step)):
                    p.drawPoint(QPointF(origin.x() % step + i * step, origin.y() % step + j * step))
        if self.cursor_pos is not None:
            if self.anchor is not None:
                p.setPen(pen(TEAL, 2, Qt.PenStyle.DashLine))
                p.drawLine(t.map(self.nodepos[self.anchor]), self.cursor_pos)
            if self.tool == "add" or self.grab_node:
                x, y = self.snap(self.cursor_pos)
                ghost = t.map(QPointF(x * 3000, y * 3000))
                p.setPen(pen(TEAL, 2, Qt.PenStyle.DashLine))
                p.setBrush(ink("#294fc6b0"))
                p.drawEllipse(ghost, r, r)
                if self.grab_node:
                    for edge in self.items[self.grab_node]["links"]:
                        if edge in self.edges:
                            other = next(n for n in self.edges[edge] if n != self.grab_node)
                            p.drawLine(ghost, t.map(self.nodepos[other]))
        for n, (a, b) in self.edges.items():
            u, v = t.map(self.nodepos[a]), t.map(self.nodepos[b])
            active = sel in (n, a, b) or n == self.hover
            col = ink("#f9c679" if active else "#7587ac")
            p.setPen(pen(col, 2.4 if active else 1.6))
            p.drawLine(u, v)
            m = (u + v) / 2
            p.setBrush(ink("#151e2b"))
            p.drawPolygon(
                QPolygonF([m + QPointF(x, y) for x, y in ((0, -6), (6, 0), (0, 6), (-6, 0))])
            )
            if self.labels and s > 0.033:
                tag(
                    p,
                    m + (QPointF(27, 0) if u.x() == v.x() else QPointF(0, -18)),
                    n,
                    "#ffd886" if active else DIM,
                )
        for n, xy in self.nodepos.items():
            pt = t.map(xy)
            active = sel == n or n in self.items[sel]["links"]
            c = "#ffdc85" if sel == n else TEAL if active or n == self.hover else "#85adb8"
            p.setBrush(
                ink(
                    "#53402a" if sel == n else "#103333" if active or n == self.hover else "#182839"
                )
            )
            p.setPen(pen(c, 2 if active else 1.35))
            p.drawEllipse(pt, r, r)
            p.setFont(font(13 if r >= 20 else 10, True, True))
            p.drawText(
                QRectF(pt.x() - r, pt.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, n
            )
        tag(
            p,
            QPointF(104, 26),
            tr("{} 个节点   /   {} 条边", len(self.nodepos), len(self.edges)),
            TEAL,
        )

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.moved.emit()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), ink("#0a111b"))
        if self.mode == "mask":
            assert self.masks is not None
            self.masks.draw(self, p, self.xf())
            self.draw_distance(p, self.xf())
        elif self.mode == "layout":
            self.stage(p, self.xf())
        else:
            self.graph(p, self.xf())
        p.end()

    def hit(self, pos):
        pt = self.scene(pos)
        t = self.xf()
        s = t.m11()
        if self.mode == "graph":
            for n, c in self.nodepos.items():
                if math.hypot(c.x() - pt.x(), c.y() - pt.y()) * s <= max(14, min(42, s * 550)):
                    return n
            for n, (a, b) in self.edges.items():
                u, v = t.map(self.nodepos[a]), t.map(self.nodepos[b])
                vec = v - u
                h = max(
                    0,
                    min(
                        1,
                        QPointF.dotProduct(pos - u, vec) / max(QPointF.dotProduct(vec, vec), 1e-12),
                    ),
                )
                diff = pos - u - vec * h
                if math.hypot(diff.x(), diff.y()) <= 7:
                    return n
            return None
        masks = self.masks if self.mode == "mask" else None
        if masks is not None:
            pt = masks.convert(pt)
        delta = 3.5 / s
        around = QRectF(pt.x() - delta, pt.y() - delta, 2 * delta, 2 * delta)
        near = []
        for n, box in self.bounds.items():
            if masks is not None and not masks.included(self.items[n]["chip"]):
                continue
            if not box.intersects(around) or (
                self.mode != "mask" and self.items[n]["role"] not in self.visible
            ):
                continue
            if self.paths[n].contains(pt):
                return n
            if self.paths[n].intersects(around):
                near.append(n)
        return near[0] if near else None

    def mouseMoveEvent(self, e):  # noqa: N802
        pos = e.position()
        pt = self.scene(pos)
        if self.drag is not None:
            prev = self.scene(self.drag)
            self.drag = pos
            self.center(self.cameras[self.mode].center + prev - pt)
        elif self.mode == "graph" and (self.grab_node or self.tool in ("add", "connect")):
            self.cursor_pos = pos
            self.hover = self.hit(pos)
            self.update()
        elif self.tool == "measure" and len(self.measure) == 1:
            self.preview_point = pt
            self.update()
        elif self.tool == "pick":
            old = self.hover
            self.hover = self.hit(pos)
            if old != self.hover:
                self.update()
        if self.mode != "graph":
            self.status.emit(f"X  {pt.x():10,.2f}    Y  {pt.y():10,.2f}  µm")
        else:
            x, y = self.snap(pos)
            self.status.emit(f"({x}, {y})  " + (self.hover or ""))

    def leaveEvent(self, e):  # noqa: N802
        self.hover = None
        self.update()
        self.status.emit("")

    def set_tool(self, t):
        self.tool = t
        self.grab_node = self.anchor = self.cursor_pos = None
        self.hover = None
        self.measure = []
        self.setCursor(
            {
                "pan": Qt.CursorShape.OpenHandCursor,
                "measure": Qt.CursorShape.CrossCursor,
                "pick": Qt.CursorShape.ArrowCursor,
                "add": Qt.CursorShape.CrossCursor,
                "connect": Qt.CursorShape.CrossCursor,
            }[t]
        )
        self.update()

    def mousePressEvent(self, e):  # noqa: N802
        self.setFocus()
        if e.button() == Qt.MouseButton.MiddleButton or (
            e.button() == Qt.MouseButton.LeftButton and (self.tool == "pan" or self.keys)
        ):
            self.drag = e.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif e.button() == Qt.MouseButton.LeftButton and self.tool == "measure":
            if len(self.measure) == 2:
                self.measure = []
            self.preview_point = None
            self.measure.append(self.scene(e.position()))
            self.update()
        elif e.button() == Qt.MouseButton.LeftButton:
            hit = self.hit(e.position())
            if self.tool == "add":
                self.edited.emit("add", "", self.snap(e.position()), "")
            elif self.tool == "connect":
                if hit not in self.nodepos:
                    self.hint.emit(tr("请点击量子比特节点"))
                elif self.anchor is None:
                    self.anchor = hit
                    self.picked.emit(hit)
                    self.hint.emit(tr("已选 {} · 选择另一端，Esc 取消", hit))
                else:
                    start = self.anchor
                    self.anchor = None
                    self.edited.emit("connect", start, None, hit)
                    self.update()
            elif hit:
                self.picked.emit(hit)
                if self.mode == "graph" and hit in self.nodepos:
                    self.grab_node = hit
                    self.press_pos = e.position()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self.grab_node and e.button() == Qt.MouseButton.LeftButton:
            name = self.grab_node
            self.grab_node = self.cursor_pos = None
            if (e.position() - self.press_pos).manhattanLength() > 5:
                self.edited.emit("move", name, self.snap(e.position()), "")
            self.update()
        if self.drag is not None:
            self.drag = None
            self.setCursor(
                Qt.CursorShape.OpenHandCursor
                if self.tool == "pan"
                else (
                    Qt.CursorShape.CrossCursor
                    if self.tool == "measure"
                    else Qt.CursorShape.ArrowCursor
                )
            )

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        self.grab_node = None
        if self.tool == "pick" and e.button() == Qt.MouseButton.LeftButton:
            hit = self.hit(e.position())
            if hit:
                self.picked.emit(hit)
                self.focus_item()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key.Key_Space:
            self.keys = True
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key.Key_Space:
            self.keys = False
        else:
            super().keyReleaseEvent(e)

    def focusOutEvent(self, e):  # noqa: N802
        self.keys = False
        self.drag = None
        super().focusOutEvent(e)

    def wheelEvent(self, e):  # noqa: N802
        at = e.position()
        orig = self.scene(at)
        camera = self.cameras[self.mode]
        lo, hi = (
            (3000, max(150000, camera.span))
            if self.mode == "graph"
            else (15, max(300000, camera.span))
        )
        camera.span = max(lo, min(hi, camera.span * 1.2 ** (-e.angleDelta().y() / 120)))
        self.center(camera.center + orig - self.scene(at))
        e.accept()

    def _geometry(self, p, visible, s, cached):
        for role in (
            "feedline",
            "drive",
            "qubit_flux",
            "coupler_flux",
            "coupler",
            "qubit",
            "resonator",
        ):
            if role not in self.visible:
                continue
            col = ink(ROLES[role][1])
            for n, it in self.items.items():
                if it["role"] != role or not visible.intersects(self.bounds[n]):
                    continue
                sel = not cached and n == self.selected
                hover = not cached and n == self.hover
                fill = ink("#fff4cd") if sel else col.lighter(127) if hover else col
                p.setPen(
                    pen(fill, 1.25 if sel or hover else 1.35 if cached else 0.45)
                    if s < 0.055 or sel or hover
                    else Qt.PenStyle.NoPen
                )
                p.setBrush(fill)
                p.drawPath((self.overview if s <= 0.1 else self.paths)[n])
