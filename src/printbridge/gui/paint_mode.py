"""Painting objects with toolheads: the tool row above the view and what each tool does."""

from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from printbridge import paint, scene
from printbridge.gui.document import Document
from printbridge.gui.viewport import Viewport
from printbridge.gui.widgets import button, hint, swatch_style
from printbridge.gui.workers import Workers

BRUSH, FILL, HEIGHT, ERASE = "brush", "fill", "height", "erase"
TOOLS = ((BRUSH, "Brush"), (FILL, "Fill"), (HEIGHT, "Height range"), (ERASE, "Erase"))
_HINTS = {
    BRUSH: "Drag on an object to paint. Drag empty space to turn the view.",
    FILL: "Click a face: it and its neighbours are painted, up to edges sharper than the angle.",
    HEIGHT: "Paints the selected object between two heights above the bed.",
    ERASE: "Drag on an object to take paint off.",
}


def _spin(low: float, high: float, value: float, suffix: str, step: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(1)
    box.setSingleStep(step)
    box.setSuffix(suffix)
    box.setValue(value)
    return box


class PaintMode(QWidget):
    """Edits PlateObject.paint; every stroke or command is one undo step."""

    redraw = Signal()  # paint changed during a stroke
    message = Signal(str)
    done = Signal()

    def __init__(self, document: Document, view: Viewport) -> None:
        super().__init__(objectName="viewbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.document, self.view = document, view
        self.workers = Workers(self)
        self.busy = False
        self.tool = BRUSH
        self.toolhead = 2
        self._stroking = False
        self._throttle = QTimer(self, singleShot=True, interval=30)
        self._throttle.timeout.connect(self.redraw.emit)

        column = QVBoxLayout(self)
        column.setContentsMargins(8, 3, 8, 5)
        column.setSpacing(3)
        row = QHBoxLayout()
        column.addLayout(row)
        self.tools = QButtonGroup(self)
        self.tool_buttons = {}
        for key, text in TOOLS:
            widget = button(text, lambda k=key: self.set_tool(k))
            widget.setCheckable(True)
            self.tools.addButton(widget)
            self.tool_buttons[key] = widget
            row.addWidget(widget)
        row.addSpacing(12)
        row.addWidget(QLabel("Toolhead"))
        self.heads = []
        for head in range(1, scene.TOOLHEADS + 1):
            widget = button(str(head), lambda n=head: self.set_toolhead(n))
            widget.setFixedSize(34, 28)
            widget.setCheckable(True)
            self.heads.append(widget)
            row.addWidget(widget)
        row.addStretch()
        row.addWidget(button("Clear object", self.clear, tip="Take all paint off"))
        row.addWidget(button("Done", self.done.emit, "primary", "Esc"))

        options = QHBoxLayout()
        column.addLayout(options)
        self.radius = _spin(0.5, 50, 3, " mm", 0.5)
        self.angle = _spin(1, 180, 30, "°", 5)
        self.low = _spin(0, 1000, 0, " mm", 1)
        self.high = _spin(0, 1000, 10, " mm", 1)
        self.apply_height = button("Paint range", self.paint_range, "primary")
        self._options = {
            "radius": (QLabel("Radius"), self.radius),
            "angle": (QLabel("Edge angle"), self.angle),
            "height": (QLabel("From"), self.low, QLabel("to"), self.high, self.apply_height),
        }
        for widgets in self._options.values():
            for widget in widgets:
                options.addWidget(widget)
        self.hint = hint()
        self.hint.setWordWrap(False)
        options.addSpacing(10)
        options.addWidget(self.hint)
        options.addStretch()

        view.paint_pressed.connect(self.press)
        view.paint_moved.connect(self.move_to)
        view.paint_released.connect(self.release)
        view.hovered.connect(self.hover)
        self.set_colours(["#ffffff"] * scene.TOOLHEADS)
        self.set_tool(BRUSH)
        self.set_toolhead(self.toolhead)
        self.hide()

    def set_colours(self, colours: list[str]) -> None:
        for widget, colour in zip(self.heads, colours, strict=False):
            widget.setStyleSheet(
                f"QPushButton {{ {swatch_style(colour)} border: 2px solid transparent; }}"
                "QPushButton:checked { border: 3px solid #00e0cc; }"
            )

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.tool_buttons[tool].setChecked(True)
        shown = {BRUSH: "radius", ERASE: "radius", FILL: "angle", HEIGHT: "height"}[tool]
        for name, widgets in self._options.items():
            for widget in widgets:
                widget.setVisible(name == shown)
        for widget in self.heads:
            widget.setEnabled(tool != ERASE)
        self.hint.setText(_HINTS[tool])
        self.view.hide_brush()

    def set_toolhead(self, head: int) -> None:
        self.toolhead = head
        for number, widget in enumerate(self.heads, 1):
            widget.setChecked(number == head)

    # Strokes

    def press(self, item: scene.PlateObject, face: int, point: np.ndarray) -> None:
        if self.busy:
            return
        self.document.select(item)
        if self.tool == HEIGHT:
            return
        if self.tool == FILL:
            head, angle = self.toolhead, self.angle.value()
            self._in_background(item, lambda copy: paint.fill(copy, face, head, angle))
            return
        self.document.begin()
        self._stroking = True
        self._dab(item, face, point)

    def move_to(self, item: scene.PlateObject, face: int, point: np.ndarray) -> None:
        if self._stroking:
            self._dab(item, face, point)

    def release(self) -> None:
        if not self._stroking:
            return
        self._stroking = False
        self._throttle.stop()
        self.document.commit()
        self.redraw.emit()

    def _dab(self, item: scene.PlateObject, face: int, point: np.ndarray) -> None:
        if item not in self.document.plate.objects:
            return  # undone while the button was held
        head = 0 if self.tool == ERASE else self.toolhead
        # The first dab on a large mesh has to work out which triangles touch.
        waiting = item._adjacency is None and len(item.triangles) > 20_000
        if waiting:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            changed = paint.brush(item, face, point, self.radius.value(), head)
        finally:
            if waiting:
                QApplication.restoreOverrideCursor()
        if changed and not self._throttle.isActive():
            self._throttle.start()

    def hover(self, item: scene.PlateObject | None, face: int, point: np.ndarray | None) -> None:
        if item is None or self.tool not in (BRUSH, ERASE):
            self.view.hide_brush()
        else:
            self.view.show_brush(point, item.face_normal(face), self.radius.value())

    # Commands

    def paint_range(self) -> None:
        objects = self.document.plate.objects
        item = self.document.selected or (objects[0] if len(objects) == 1 else None)
        if item is None:
            self.message.emit("Click the object to paint first, then “Paint range”.")
            return
        low, high, head = self.low.value(), self.high.value(), self.toolhead
        if high <= low:
            self.message.emit("The upper height must be above the lower one.")
            return
        self._in_background(item, lambda copy: paint.paint_height(copy, low, high, head))

    def clear(self) -> None:
        objects = self.document.plate.objects
        item = self.document.selected or (objects[0] if len(objects) == 1 else None)
        if item is None or self.busy:
            self.message.emit("Click the object to clear first.")
            return
        with self.document.editing():
            paint.clear(item)

    def _in_background(self, item: scene.PlateObject, change) -> None:
        """Run a command that may take long on a copy, then take over its paint."""
        if self.busy:
            return
        copy = replace(item)
        before = (item.paint, item.x, item.y, item.rotation, item.scale, item.mirrored,
                  item.toolhead)
        self._set_busy(True)
        self.message.emit("Painting…")

        def finished(_: object) -> None:
            self._set_busy(False)
            now = (item.paint, item.x, item.y, item.rotation, item.scale, item.mirrored,
                   item.toolhead)
            if item not in self.document.plate.objects or now[0] is not before[0] or (
                now[1:] != before[1:]
            ):
                self.message.emit("The object changed meanwhile, so it was not painted.")
                return
            item._adjacency = copy._adjacency
            with self.document.editing():
                item.paint = copy.paint
            self.message.emit("Painted.")

        def failed(error: Exception) -> None:
            self._set_busy(False)
            self.message.emit(f"Could not paint: {error}")

        self.workers.run(lambda: change(copy), finished, failed)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.setEnabled(not busy)
