"""Native VTK interactor. Imported only when the optional 3D tab is opened."""

from bisect import bisect_right

import numpy as np
import vtkmodules.vtkInteractionStyle  # noqa: F401  Register the native camera style.
import vtkmodules.vtkRenderingOpenGL2  # noqa: F401  Register the OpenGL backend.
from PySide6.QtCore import QEvent, Qt, Signal
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPlane, vtkPolyData
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkIOImage import vtkPNGWriter
from vtkmodules.vtkRenderingCore import (
    vtkActor,
    vtkCellPicker,
    vtkPolyDataMapper,
    vtkRenderer,
    vtkWindowToImageFilter,
)


def _cells(faces):
    cells = vtkCellArray()
    offsets = np.arange(0, 3 * (len(faces) + 1), 3, dtype=np.int64)
    cells.SetData(
        numpy_to_vtkIdTypeArray(offsets, deep=True),
        numpy_to_vtkIdTypeArray(np.asarray(faces, dtype=np.int64).ravel(), deep=True),
    )
    return cells


def _actor(points, faces):
    mesh = vtkPolyData()
    mesh.SetPoints(points)
    mesh.SetPolys(_cells(faces))
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(mesh)
    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetInterpolationToFlat()
    actor.GetProperty().BackfaceCullingOn()
    return actor


class Viewport(QVTKRenderWindowInteractor):
    picked = Signal(str, int)

    def __init__(self, parent):
        super().__init__(parent)
        self.renderer = vtkRenderer()
        self.GetRenderWindow().AddRenderer(self.renderer)
        self.GetRenderWindow().SetAlphaBitPlanes(1)
        self.GetRenderWindow().SetMultiSamples(0)
        self.renderer.UseDepthPeelingOn()
        self.renderer.UseFXAAOn()
        self.renderer.SetMaximumNumberOfPeels(8)
        self.GetRenderWindow().GetInteractor().SetInteractorStyle(
            vtkInteractorStyleTrackballCamera()
        )
        self.entries = []
        self.overlays = []
        self.section = vtkPlane()
        self.press = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.installEventFilter(self)

    def set_theme(self, light):
        self.renderer.SetBackground(*((0.85, 0.90, 0.95) if light else (0.045, 0.078, 0.12)))
        self.renderer.SetBackground2(*((0.97, 0.98, 1.0) if light else (0.11, 0.18, 0.24)))
        self.renderer.GradientBackgroundOn()
        self.draw()

    def draw(self):
        if self.isVisible():
            self.GetRenderWindow().Render()

    def clear_scene(self):
        self.renderer.RemoveAllViewProps()
        self.entries.clear()
        self.overlays.clear()
        self.draw()

    def load(self, layers):
        self.clear_scene()
        for row in layers:
            points = vtkPoints()
            points.SetData(
                numpy_to_vtk(np.asarray(row["vertices"], dtype=np.float64) / 1000, deep=True)
            )
            faces = np.asarray(row["faces"])
            actor = _actor(points, faces)
            if row["z_um"] is None:
                actor.GetProperty().BackfaceCullingOff()
            actor.GetProperty().SetAmbient(0.42)
            actor.GetProperty().SetDiffuse(0.58)
            self.renderer.AddActor(actor)
            self.entries.append((row, actor, points, faces))
        self.fit()

    def fit(self, top=False, *, underside=False):
        camera = self.renderer.GetActiveCamera()
        camera.SetPosition(*((0, 0, -1 if underside else 1) if top else (1.05, -1.45, 1.2)))
        camera.SetFocalPoint(0, 0, 0)
        camera.SetViewUp(*((0, 1, 0) if top else (0, 0, 1)))
        camera.ParallelProjectionOn()
        self.renderer.ResetCamera()
        camera.Zoom(1.2)
        self.draw()

    def select_object(self, name):
        for _, actor in self.overlays:
            self.renderer.RemoveActor(actor)
        self.overlays.clear()
        for i, (row, _, points, faces) in enumerate(self.entries):
            start = 0
            for end, owner in row["owners"]:
                if owner == name and end > start:
                    actor = _actor(points, faces[start:end])
                    actor.PickableOff()
                    actor.GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
                    actor.GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(0, -3)
                    prop = actor.GetProperty()
                    prop.SetColor(1.0, 0.54, 0.12)
                    prop.SetAmbient(1.0)
                    prop.SetDiffuse(0.0)
                    self.renderer.AddActor(actor)
                    self.overlays.append((i, actor))
                start = end

    def apply(self, visible, colors, opacity, spread, axis, level):
        all_actors = [(i, actor) for i, (_, actor, _, _) in enumerate(self.entries)] + self.overlays
        for i, actor in all_actors:
            row = self.entries[i][0]
            actor.SetVisibility(i in visible)
            actor.SetPosition(0, 0, spread * (1 if row["die"] == "quantum" else -1))
            if actor is self.entries[i][1]:
                actor.GetProperty().SetColor(*colors[i])
                actor.GetProperty().SetOpacity(
                    opacity
                    if row["role"] == "substrate"
                    else 0.32 if row["role"] == "ground" else 1
                )
            actor.GetMapper().RemoveAllClippingPlanes()
        if axis is not None and visible:
            bounds = self.renderer.ComputeVisiblePropBounds()
            origin = [0.0, 0.0, 0.0]
            lo, hi = bounds[2 * axis : 2 * axis + 2]
            origin[axis] = lo + (hi - lo) * level
            self.section.SetOrigin(*origin)
            self.section.SetNormal(*(int(i == axis) for i in range(3)))
            for _, actor in all_actors:
                actor.GetMapper().AddClippingPlane(self.section)
        if visible:
            self.renderer.ResetCameraClippingRange()
        self.draw()

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.press = event.position()
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self.press is not None and (self.press - event.position()).manhattanLength() < 5:
                sz = self.GetRenderWindow().GetSize()
                x = event.position().x() * sz[0] / max(1, self.width())
                y = sz[1] - 1 - event.position().y() * sz[1] / max(1, self.height())
                self.pick_at(x, y)
            self.press = None
        return super().eventFilter(obj, event)

    def pick_at(self, x, y):
        picker = vtkCellPicker()
        picker.SetTolerance(0.00002)
        picker.PickFromListOn()
        for row, actor, _, _ in self.entries:
            if actor.GetVisibility() and row["role"] not in {"substrate", "ground"}:
                picker.AddPickList(actor)
        if not picker.Pick(x, y, 0, self.renderer):
            for row, actor, _, _ in self.entries:
                if actor.GetVisibility() and row["role"] in {"substrate", "ground"}:
                    picker.AddPickList(actor)
            if not picker.Pick(x, y, 0, self.renderer):
                return
        for i, (row, actor, _, _) in enumerate(self.entries):
            if picker.GetActor() == actor:
                ends = [end for end, _ in row["owners"]]
                at = bisect_right(ends, picker.GetCellId())
                owner = row["owners"][at][1] if at < len(ends) else ""
                self.picked.emit(owner, i)
                return

    def save_png(self, path):
        capture = vtkWindowToImageFilter()
        capture.SetInput(self.GetRenderWindow())
        writer = vtkPNGWriter()
        writer.SetFileName(str(path))
        writer.SetInputConnection(capture.GetOutputPort())
        writer.Write()
        return writer.GetErrorCode() == 0
