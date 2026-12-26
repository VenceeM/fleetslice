"""The 3D plate: objects while preparing, toolpaths while previewing."""

import math

import numpy as np
import pyqtgraph.opengl as gl
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QVector3D

from fleetslice import mesh, paint, scene
from fleetslice.gui import picking, theme

_CLICK = 4  # pixels the mouse may move and still count as a click
_STROKE_STEP = 6  # pixels between the dabs of a paint stroke
_STROKE_DABS = 12  # most dabs made for one mouse movement
_DAB_BUDGET = 500_000  # dabs times triangles, so that large meshes keep up


def rgba(name: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    return (*QColor(name).getRgbF()[:3], alpha)


def box_edges(low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """The twelve edges of a box, as pairs of points."""
    corners = np.array(
        [[(low, high)[i >> axis & 1][axis] for axis in range(3)] for i in range(8)], np.float32
    )
    pairs = [(a, a | bit) for bit in (1, 2, 4) for a in range(8) if not a & bit]
    return corners[np.array(pairs).ravel()]


class Viewport(gl.GLViewWidget):
    picked = Signal(object)  # a PlateObject, or None for the empty bed
    drag_started = Signal()
    dragged = Signal(float, float)  # movement in mm since the last signal
    drag_finished = Signal()
    face_picked = Signal(object, int)  # object and triangle, while laying flat
    nudged = Signal(float, float)
    paint_pressed = Signal(object, int, object)  # object, triangle, point on it
    paint_moved = Signal(object, int, object)
    paint_released = Signal()
    hovered = Signal(object, int, object)  # as above, or (None, 0, None), while painting

    def __init__(self) -> None:
        super().__init__()
        self.setBackgroundColor(theme.VIEW)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)
        self.bed = scene.Bed()
        self.objects: list[scene.PlateObject] = []
        self.laying_flat = False
        self.editable = True
        self.painting = False  # the left button paints instead of moving objects
        self._stroke = False
        self._ring: gl.GLLinePlotItem | None = None
        self._plane: list = []
        self._preview = False
        self._bed_items: list = []
        self._meshes: dict[int, tuple[tuple, gl.GLMeshItem, object]] = {}
        self._tower: list = []
        self._lines: gl.GLLinePlotItem | None = None
        self._press: QPointF | None = None
        self._last: QPointF | None = None
        self._grab: tuple[float, np.ndarray] | None = None  # plane height and last point
        self._moved = self._dragging = False
        self.set_bed(self.bed)

    # Scene

    def set_bed(self, bed: scene.Bed) -> None:
        self.bed = bed
        for item in self._bed_items:
            self.removeItem(item)
        x0, y0, x1, y1 = bed.x0, bed.y0, bed.x1, bed.y1
        quad = np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], np.float32)
        plate = gl.GLMeshItem(
            vertexes=np.column_stack([quad, np.full(4, -0.3, np.float32)]),
            faces=np.array([(0, 1, 2), (0, 2, 3)]),
            color=rgba(theme.BED),
            smooth=False,
        )
        self._bed_items = [plate]
        for spacing, alpha in ((10, 30), (50, 80)):
            lines = []
            for x in np.arange(x0, x1 + 0.1, spacing):
                lines += [(x, y0, -0.15), (x, y1, -0.15)]
            for y in np.arange(y0, y1 + 0.1, spacing):
                lines += [(x0, y, -0.15), (x1, y, -0.15)]
            self._bed_items.append(gl.GLLinePlotItem(
                pos=np.array(lines, np.float32), color=(1, 1, 1, alpha / 255),
                mode="lines", glOptions="translucent",
            ))
        # The front edge, so left and right cannot be confused after turning the view.
        front = np.array([(x0, y0 - 3, 0), (x1, y0 - 3, 0)], np.float32)
        self._bed_items.append(
            gl.GLLinePlotItem(pos=front, color=rgba(theme.ACCENT), width=3, mode="lines")
        )
        for area in bed.excluded:  # nothing may be printed here
            corners = area.corners()
            self._bed_items.append(gl.GLMeshItem(
                vertexes=np.column_stack([corners, np.full(4, -0.2)]).astype(np.float32),
                faces=np.array([(0, 1, 2), (0, 2, 3)]),
                color=rgba(theme.ACCENT, 0.35),
                smooth=False,
                glOptions="translucent",
            ))
        for item in self._bed_items:
            self.addItem(item)
        self.reset_camera()

    def reset_camera(self) -> None:
        self.opts["center"] = QVector3D(*self.bed.centre, 15)
        self.setCameraPosition(
            distance=max(self.bed.width, self.bed.depth) * 1.55, elevation=42, azimuth=-90
        )

    def top_view(self) -> None:
        self.reset_camera()
        self.setCameraPosition(elevation=90)

    def show_objects(
        self,
        objects: list[scene.PlateObject],
        selected: scene.PlateObject | None,
        colours: list[str],
        bad: set[int],
        keep: set[int] = frozenset(),
    ) -> None:
        """colours holds one filament colour per toolhead; bad holds ids of misplaced objects.

        keep holds ids of objects on other plates, whose models stay ready but hidden.
        """
        self.objects = objects
        shown = {id(item) for item in objects}
        for key in set(self._meshes) - shown:
            if key in keep:
                self._meshes[key][1].setVisible(False)
            else:
                self.removeItem(self._meshes.pop(key)[1])
        for item in objects:
            colour = colours[(item.toolhead - 1) % len(colours)]
            chosen, wrong = item is selected, id(item) in bad
            key = (
                id(item.triangles), id(item.paint), item.rotation, item.scale, item.mirrored,
                colour, tuple(colours) if item.paint else None, chosen, wrong,
            )
            old = self._meshes.get(id(item))
            if old is None or old[0] != key:
                if old:
                    self.removeItem(old[1])
                node = self._build(item, colours, chosen, wrong)
                # The paint is kept so that its id cannot be reused by a later one.
                self._meshes[id(item)] = key, node, item.paint
            node = self._meshes[id(item)][1]
            node.resetTransform()
            node.translate(item.x, item.y, 0)
            node.setVisible(not self._preview)

    def _build(
        self, item: scene.PlateObject, colours: list[str], chosen: bool, wrong: bool
    ) -> gl.GLMeshItem:
        palette = np.array([rgba(colour)[:3] for colour in colours], np.float32)
        if wrong:
            error = np.array(rgba(theme.SEVERITY["error"])[:3], np.float32)
            palette = palette * 0.35 + error * 0.65
        if chosen:
            palette = palette * 0.7 + np.array(rgba(theme.ACCENT)[:3], np.float32) * 0.3
        if item.paint:
            placed, heads, _ = paint.leaves(item)
        else:
            placed, heads = item.placed(), np.full(len(item.triangles), item.toolhead)
        local = placed - np.array([item.x, item.y, 0], np.float32)
        faces = mesh.face_colours(local, (1.0, 1.0, 1.0))
        faces[:, :3] *= palette[(heads.astype(int) - 1) % len(palette)]
        node = gl.GLMeshItem(
            vertexes=local.reshape(-1, 3),
            faces=np.arange(len(local) * 3).reshape(-1, 3),
            faceColors=faces,
            smooth=False,
        )
        self.addItem(node)
        if chosen:
            low, high = local.min(axis=(0, 1)) - 0.5, local.max(axis=(0, 1)) + 0.5
            outline = gl.GLLinePlotItem(
                pos=box_edges(low, high), color=rgba(theme.ACCENT), width=2, mode="lines"
            )
            outline.setParentItem(node)
        return node

    def show_plane(self, corners: list | None) -> None:
        """A translucent rectangle where an object is about to be cut; None removes it."""
        for item in self._plane:
            self.removeItem(item)
        self._plane = []
        if corners is None:
            return
        points = np.array(corners, np.float32)
        self._plane = [
            gl.GLMeshItem(
                vertexes=points, faces=np.array([(0, 1, 2), (0, 2, 3)]),
                color=rgba(theme.ACCENT, 0.35), smooth=False, glOptions="translucent",
            ),
            gl.GLLinePlotItem(
                pos=points[[0, 1, 1, 2, 2, 3, 3, 0]], color=rgba(theme.ACCENT), width=2,
                mode="lines",
            ),
        ]
        for item in self._plane:
            self.addItem(item)

    def show_brush(self, point: np.ndarray, normal: np.ndarray, radius: float) -> None:
        """Outline the brush on the face under the cursor."""
        side = np.cross(normal, (0.0, 0.0, 1.0) if abs(normal[2]) < 0.9 else (1.0, 0.0, 0.0))
        side /= np.linalg.norm(side)
        other = np.cross(normal, side)
        angle = np.linspace(0, 2 * np.pi, 49)[:, None]
        ring = point + normal * 0.15 + radius * (np.cos(angle) * side + np.sin(angle) * other)
        if self._ring is None:
            self._ring = gl.GLLinePlotItem(color=(1, 1, 1, 1), width=2, glOptions="translucent")
            self.addItem(self._ring)
        self._ring.setData(pos=ring.astype(np.float32))
        self._ring.setVisible(True)

    def hide_brush(self) -> None:
        if self._ring:
            self._ring.setVisible(False)

    def set_painting(self, on: bool) -> None:
        self.painting = on
        self._stroke = False
        self.setMouseTracking(on)
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
        if not on:
            self.hide_brush()

    def show_tower(self, area: scene.Rect | None, height: float) -> None:
        for item in self._tower:
            self.removeItem(item)
        self._tower = []
        if area is None:
            return
        low = np.array([area.x0, area.y0, 0], np.float32)
        high = np.array([area.x1, area.y1, max(height, 1)], np.float32)
        floor = np.array(
            [(area.x0, area.y0, 0.1), (area.x1, area.y0, 0.1),
             (area.x1, area.y1, 0.1), (area.x0, area.y1, 0.1)], np.float32,
        )
        self._tower = [
            gl.GLMeshItem(
                vertexes=floor, faces=np.array([(0, 1, 2), (0, 2, 3)]),
                color=rgba(theme.FEATURES["Prime tower"], 0.3), smooth=False,
                glOptions="translucent",
            ),
            gl.GLLinePlotItem(
                pos=box_edges(low, high), color=rgba(theme.FEATURES["Prime tower"], 0.6),
                mode="lines", glOptions="translucent",
            ),
        ]
        for item in self._tower:
            item.setVisible(not self._preview)
            self.addItem(item)

    def show_toolpaths(self, points: np.ndarray, colours: np.ndarray) -> None:
        """points and colours hold two entries per printed line."""
        if self._lines is None:
            self._lines = gl.GLLinePlotItem(mode="lines", width=1.5, glOptions="opaque")
            self.addItem(self._lines)
        if len(points):
            self._lines.setData(pos=points, color=colours)
        self._lines.setVisible(self._preview and len(points) > 0)

    def clear_toolpaths(self) -> None:
        if self._lines:
            self.removeItem(self._lines)
            self._lines = None

    def set_preview(self, preview: bool) -> None:
        self._preview = preview
        for _, node, _ in self._meshes.values():
            node.setVisible(not preview)
        if preview:
            self.hide_brush()
        for item in self._tower:
            item.setVisible(not preview)
        if self._lines:
            self._lines.setVisible(preview)

    # Picking

    def ray(self, position: QPointF) -> tuple[np.ndarray, np.ndarray]:
        """Origin and direction, in bed coordinates, of the line under a screen position."""
        width, height = max(1, self.width()), max(1, self.height())
        spread = math.tan(math.radians(self.opts["fov"]) / 2)
        x = (2 * position.x() / width - 1) * spread
        y = (1 - 2 * position.y() / height) * spread * height / width
        to_world, _ = self.viewMatrix().inverted()
        origin = to_world.map(QVector3D(0, 0, 0))
        direction = to_world.mapVector(QVector3D(x, y, -1))
        return np.array(origin.toTuple()), np.array(direction.toTuple())

    def screen_position(self, point: tuple[float, float, float]) -> QPointF:
        """Where a point in bed coordinates appears in the widget."""
        seen = self.viewMatrix().map(QVector3D(*point))
        spread = math.tan(math.radians(self.opts["fov"]) / 2) * -seen.z()
        width, height = self.width(), self.height()
        return QPointF(
            (seen.x() / spread + 1) * width / 2,
            (1 - seen.y() / (spread * height / width)) * height / 2,
        )

    def pick(self, position: QPointF) -> tuple[scene.PlateObject, int, np.ndarray] | None:
        """The object under the cursor, the triangle hit and where."""
        origin, direction = self.ray(position)
        best = None
        for item in self.objects:
            hit = picking.hit_triangle(origin, direction, item.placed())
            if hit and (best is None or hit[1] < best[2]):
                best = item, hit[0], hit[1]
        return best and (best[0], best[1], origin + best[2] * direction)

    # Input

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        self._press = self._last = event.position()
        self._moved = self._dragging = False
        self._grab = None
        if event.button() != Qt.MouseButton.LeftButton or self._preview or not self.editable:
            return
        hit = self.pick(event.position())
        if self.painting:
            if hit:
                self._stroke = True
                self.paint_pressed.emit(*hit)
        elif self.laying_flat:
            if hit:
                self.face_picked.emit(hit[0], hit[1])
                self._press = None
        else:
            if hit:
                self.picked.emit(hit[0])
                self._grab = float(hit[2][2]), hit[2]

    def mouseMoveEvent(self, event) -> None:
        position = event.position()
        if self.painting and not self._preview and self._move_paint(position, event.buttons()):
            return
        if self._press is None or self._last is None:
            return
        if not self._moved and (position - self._press).manhattanLength() < _CLICK:
            return
        self._moved = True
        step, self._last = position - self._last, position
        buttons = event.buttons()
        if self._grab and buttons & Qt.MouseButton.LeftButton:
            height, start = self._grab
            point = picking.on_plane(*self.ray(position), height)
            if point is not None:
                if not self._dragging:
                    self._dragging = True
                    self.drag_started.emit()
                self._grab = height, point
                self.dragged.emit(float(point[0] - start[0]), float(point[1] - start[1]))
        elif buttons & Qt.MouseButton.LeftButton:
            self.orbit(-step.x(), step.y())
        else:
            self.pan(step.x(), step.y(), 0, relative="view-upright")

    def _move_paint(self, position: QPointF, buttons) -> bool:
        """Follow the cursor while painting. False leaves the movement to turn or pan."""
        if self._stroke and buttons & Qt.MouseButton.LeftButton:
            step = position - self._last
            faces = sum(len(item.triangles) for item in self.objects)
            most = max(1, min(_STROKE_DABS, _DAB_BUDGET // max(1, faces)))
            dabs = min(most, max(1, round(step.manhattanLength() / _STROKE_STEP)))
            for number in range(1, dabs + 1):
                if hit := self.pick(self._last + step * (number / dabs)):
                    self.paint_moved.emit(*hit)
                    if number == dabs:
                        self.hovered.emit(*hit)
            self._last = position
            return True
        if not buttons:
            self.hovered.emit(*(self.pick(position) or (None, 0, None)))
            return True
        return False

    def leaveEvent(self, event) -> None:
        self.hide_brush()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._stroke:
            if event.button() == Qt.MouseButton.LeftButton:
                self._stroke = False
                self._press = None
                self.paint_released.emit()
            return
        if self._dragging:
            self.drag_finished.emit()
        elif (
            self._press is not None and not self._moved and self._grab is None
            and event.button() == Qt.MouseButton.LeftButton
            and self.editable and not self._preview and not self.laying_flat
            and not self.painting
        ):
            self.picked.emit(None)  # a click on the empty bed, not the start of an orbit
        self._press = self._grab = None
        self._dragging = False

    def keyPressEvent(self, event) -> None:
        arrows = {
            Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1),
        }
        if event.key() in arrows and not self._preview and self.editable:
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            x, y = arrows[event.key()]
            self.nudged.emit(x * step, y * step)
        else:
            super().keyPressEvent(event)
