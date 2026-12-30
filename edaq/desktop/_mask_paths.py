"""Process-local Qt path cache. Never read Qt streams from a user-selected mask folder."""

from PySide6.QtCore import QByteArray, QDataStream, QIODevice
from PySide6.QtGui import QPainterPath

from ._i18n import tr


def _draw_loop(path, points, dbu):
    first = next(points)
    path.moveTo(first.x * dbu, first.y * dbu)
    for p in points:
        path.lineTo(p.x * dbu, p.y * dbu)
    path.closeSubpath()


def _tiles(region, dbu):
    tiles: dict[tuple[int, int], QPainterPath] = {}
    for poly in region.each():
        center = poly.bbox().center()
        key = int(center.x * dbu // 4000), int(center.y * dbu // 4000)
        if key not in tiles:
            tiles[key] = QPainterPath()
        path = tiles[key]
        _draw_loop(path, poly.each_point_hull(), dbu)
        for i in range(poly.holes()):
            _draw_loop(path, poly.each_point_hole(i), dbu)
    return tiles.values()


class PathWriter:
    def __init__(self):
        self.buffer = QByteArray()
        self.stream = QDataStream(self.buffer, QIODevice.OpenModeFlag.WriteOnly)
        self.count = 0

    def add(self, region, dbu):
        index = self.count
        self.count += 1
        for geometry in (region, region.smoothed(max(1, round(1.5 / dbu)))):
            parts = _tiles(geometry, dbu)
            self.stream.writeUInt32(len(parts))
            for path in parts:
                self.stream << path
        return index

    def save(self, file):
        if self.stream.status() != QDataStream.Status.Ok:
            raise OSError(tr("无法写入图层缓存"))
        file.write_bytes(self.buffer.data())


def load_paths(file):
    stream = QDataStream(QByteArray(file.read_bytes()))
    result = []
    while not stream.atEnd():
        levels = []
        for _ in range(2):
            paths = []
            for _ in range(stream.readUInt32()):
                path = QPainterPath()
                stream >> path
                paths.append((path.boundingRect(), path))
            levels.append(paths)
        if stream.status() != QDataStream.Status.Ok:
            raise OSError(tr("图层缓存不完整"))
        result.append(levels)
    return result
