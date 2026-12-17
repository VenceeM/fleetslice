"""The 3D plate: a model while preparing, toolpaths while previewing."""

import numpy as np
import pyqtgraph.opengl as gl
from PySide6.QtGui import QColor, QVector3D

from printbridge import gcode, mesh
from printbridge.gui import theme

BACKGROUND = "#3a3a40"


def rgb(name: str) -> tuple[float, float, float]:
    return QColor(name).getRgbF()[:3]


class Viewport(gl.GLViewWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setBackgroundColor(BACKGROUND)
        self.bed = (270.0, 270.0)
        self._grid: list = []
        self._model: gl.GLMeshItem | None = None
        self._lines: gl.GLLinePlotItem | None = None
        self._points = np.empty((0, 3), np.float32)
        self._colours = np.empty((0, 4), np.float32)
        self.set_bed(*self.bed)

    def set_bed(self, width: float, depth: float) -> None:
        self.bed = (width, depth)
        for item in self._grid:
            self.removeItem(item)
        self._grid = []
        for spacing, alpha in ((10, 45), (50, 110)):
            grid = gl.GLGridItem(color=(255, 255, 255, alpha))
            grid.setSize(width, depth)
            grid.setSpacing(spacing, spacing)
            grid.translate(width / 2, depth / 2, 0)
            self.addItem(grid)
            self._grid.append(grid)
        self.reset_camera()

    def reset_camera(self) -> None:
        self.opts["center"] = QVector3D(self.bed[0] / 2, self.bed[1] / 2, 20)
        self.setCameraPosition(distance=max(self.bed) * 1.65, elevation=38, azimuth=-90)

    def show_model(self, triangles: np.ndarray, colour: str) -> None:
        self.clear_model()
        self._model = gl.GLMeshItem(
            vertexes=triangles.reshape(-1, 3),
            faces=np.arange(len(triangles) * 3).reshape(-1, 3),
            faceColors=mesh.face_colours(triangles, rgb(colour)),
            smooth=False,
        )
        self.addItem(self._model)

    def clear_model(self) -> None:
        if self._model:
            self.removeItem(self._model)
            self._model = None

    def load_toolpaths(self, paths: gcode.Toolpaths) -> None:
        self.clear_toolpaths()
        palette = {name: rgb(colour) for name, colour in theme.FEATURES.items()}
        other = rgb(theme.OTHER_FEATURE)
        colours = np.ones((len(paths.kinds), 4), np.float32)
        colours[:, :3] = [palette.get(kind, other) for kind in paths.kinds] or np.empty((0, 3))
        self._points, self._colours = paths.points, np.repeat(colours, 2, axis=0)
        self._lines = gl.GLLinePlotItem(mode="lines", width=1.5, glOptions="opaque")
        self.addItem(self._lines)

    def show_segments(self, count: int) -> None:
        if self._lines:
            self._lines.setData(pos=self._points[: count * 2], color=self._colours[: count * 2])

    def clear_toolpaths(self) -> None:
        if self._lines:
            self.removeItem(self._lines)
            self._lines = None

    def set_preview(self, preview: bool) -> None:
        if self._model:
            self._model.setVisible(not preview)
        if self._lines:
            self._lines.setVisible(preview)
