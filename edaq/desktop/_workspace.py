"""Persist dock arrangements and keep owned windows reachable across screen changes."""

from PySide6.QtCore import QByteArray, QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget


def fit_screen(rect, area):
    result = QRect(rect)
    result.setSize(rect.size().boundedTo(area.size()))
    result.moveLeft(max(area.left(), min(rect.left(), area.right() - result.width() + 1)))
    result.moveTop(max(area.top(), min(rect.top(), area.bottom() - result.height() + 1)))
    return result


def screen_for(rect, areas):
    """Prefer the greatest overlap, then the nearest available screen."""
    return max(
        range(len(areas)),
        key=lambda i: (
            (
                rect.intersected(areas[i]).width() * rect.intersected(areas[i]).height()
                if rect.intersects(areas[i])
                else 0
            ),
            -(rect.center() - areas[i].center()).manhattanLength(),
        ),
    )


class Workspace(QObject):
    def __init__(self, window, settings, redraw):
        super().__init__(window)
        self.window = window
        self.settings = settings
        self.redraw = redraw
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        self.app = app
        self.tracked = set()
        self.screens = set()
        self.minimums = {}
        self.pending = QTimer(self)
        self.pending.setSingleShot(True)
        self.pending.setInterval(80)
        self.pending.timeout.connect(self.adjust)
        app.installEventFilter(self)
        app.screenAdded.connect(self.connect_screen)
        app.screenRemoved.connect(self.schedule)
        for screen in app.screens():
            self.connect_screen(screen)

    def connect_screen(self, screen):
        if screen in self.screens:
            return
        self.screens.add(screen)
        screen.availableGeometryChanged.connect(self.schedule)
        screen.logicalDotsPerInchChanged.connect(self.schedule)
        screen.destroyed.connect(lambda *_: self.screens.discard(screen))
        self.schedule()

    def schedule(self, *_):
        self.pending.start()

    def owned(self, window):
        if window is self.window:
            return True
        parent = window.parentWidget()
        while parent is not None:
            if parent is self.window:
                return True
            parent = parent.parentWidget()
        handle = window.windowHandle()
        return bool(handle and handle.transientParent() == self.window.windowHandle())

    def eventFilter(self, obj, event):  # noqa: N802
        if isinstance(obj, QWidget) and obj.isWindow() and self.owned(obj):
            if event.type() == QEvent.Type.Show:
                self.minimums.setdefault(obj, obj.minimumSize())
                handle = obj.windowHandle()
                if handle and handle not in self.tracked:
                    self.tracked.add(handle)
                    handle.screenChanged.connect(self.schedule)
                    handle.destroyed.connect(lambda *_: self.tracked.discard(handle))
                self.schedule()
            elif event.type() == QEvent.Type.DevicePixelRatioChange:
                self.schedule()
        return False

    def adjust(self):
        screens = self.app.screens()
        if not screens:
            return
        areas = [s.availableGeometry() for s in screens]
        for window in self.app.topLevelWidgets():
            if (
                not window.isVisible()
                or not self.owned(window)
                or window.windowType() == Qt.WindowType.Popup
            ):
                continue
            rect = window.frameGeometry()
            index = screen_for(rect, areas)
            area = areas[index]
            if window.windowHandle() and window.windowHandle().screen() != screens[index]:
                window.windowHandle().setScreen(screens[index])
            minimum = self.minimums.setdefault(window, window.minimumSize())
            delta = rect.size() - window.size()
            window.setMinimumSize(
                min(minimum.width(), max(1, area.width() - delta.width())),
                min(minimum.height(), max(1, area.height() - delta.height())),
            )
            if not window.isMaximized() and not window.isFullScreen():
                target = fit_screen(rect, area)
                if target != rect:
                    window.resize(target.size() - delta)
                    window.move(target.topLeft())
            self.redraw(window)
            window.update()

    def restore(self):
        geometry = self.settings.value("window/geometry")
        state = self.settings.value("window/docks")
        restored = isinstance(geometry, QByteArray) and self.window.restoreGeometry(geometry)
        if isinstance(state, QByteArray):
            self.window.restoreState(state, 1)
        self.schedule()
        return restored

    def save(self):
        self.settings.setValue("window/geometry", self.window.saveGeometry())
        self.settings.setValue("window/docks", self.window.saveState(1))
        self.settings.sync()

    def reset(self):
        for dock, area in (
            (self.window.left, Qt.DockWidgetArea.LeftDockWidgetArea),
            (self.window.right, Qt.DockWidgetArea.RightDockWidgetArea),
        ):
            dock.setFloating(False)
            self.window.addDockWidget(area, dock)
            dock.show()
        self.window.resizeDocks(
            [self.window.left, self.window.right], [240, 282], Qt.Orientation.Horizontal
        )
        self.settings.remove("window/docks")
        self.schedule()
