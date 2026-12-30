"""Bounded CPU raster cache for continuous far-field navigation."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter


class Overview:
    """Store world Y increasing down the image. The viewport handles Y and die flips."""

    def __init__(self, bounds):
        self.bounds = bounds.adjusted(-100, -100, 100, 100)
        # Alternating a process layer on and off should not re-rasterize the entire die.
        self.frames: dict[object, tuple[QImage, QImage]] = {}

    def draw(self, painter, key, render):
        from . import _colors

        key = (_colors.theme, key)
        rect = self.bounds
        if key in self.frames:
            image, small = self.frames.pop(key)
        else:
            if len(self.frames) == 2:
                del self.frames[next(iter(self.frames))]
            scale = 2304 / max(rect.width(), rect.height())
            width = max(1, round(rect.width() * scale))
            height = max(1, round(rect.height() * scale))
            image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter2 = QPainter(image)
            try:
                painter2.scale(width / rect.width(), height / rect.height())
                painter2.translate(-rect.left(), -rect.top())
                render(painter2, rect)
            finally:
                painter2.end()
            small = image.scaled(
                max(1, width // 2),
                max(1, height // 2),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self.frames[key] = (image, small)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        size = abs(painter.deviceTransform().m11()) * max(rect.width(), rect.height())
        painter.drawImage(QRectF(rect), small if size < 1050 else image)
        painter.restore()
