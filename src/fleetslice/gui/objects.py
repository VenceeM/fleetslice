"""The list of objects and the fields that move, turn and size the selected one."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fleetslice import schema
from fleetslice.gui.document import Document
from fleetslice.gui.widgets import button, combo, hint

AXES = "XYZ"


def number(low: float, high: float, suffix: str, step: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(1)
    box.setSingleStep(step)
    box.setSuffix(suffix)
    box.setKeyboardTracking(False)  # one undo step per typed value, not per digit
    return box


class ObjectPanel(QWidget):
    settings_requested = Signal()

    def __init__(self, document: Document) -> None:
        super().__init__()
        self.document = document
        self.default_toolhead = 1
        self._filling = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 6, 0, 0)

        new = QHBoxLayout()
        self.new_label = QLabel("New objects use")
        new.addWidget(self.new_label)
        self.new_toolhead = combo(tuple(f"Toolhead {n}" for n in range(1, 5)))
        new.addWidget(self.new_toolhead, 1)
        column.addLayout(new)
        self.list = QListWidget()
        self.list.setMinimumHeight(70)
        self.list.setMaximumHeight(130)
        self.list.currentRowChanged.connect(self._row_chosen)
        column.addWidget(self.list)
        self.nothing = hint("Select an object to move, turn or resize it.")
        column.addWidget(self.nothing)

        self.fields = QWidget()
        form = QFormLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 0)
        self.toolhead = combo(tuple(f"Toolhead {n}" for n in range(1, 5)))
        self.toolhead.currentIndexChanged.connect(lambda _: self._set_toolhead())
        form.addRow("Toolhead", self.toolhead)
        self.form = form
        self.position = [number(-500, 800, "", 1) for _ in range(2)]
        self.rotation = [number(-360, 360, "°", 15) for _ in range(3)]
        self.scale = [number(1, 10000, "%", 5) for _ in range(3)]
        for label, boxes, action in (
            ("Position X Y", self.position, self._set_position),
            ("Rotate X Y Z", self.rotation, self._set_rotation),
            ("Scale X Y Z", self.scale, self._set_scale),
        ):
            row = QHBoxLayout()
            row.setSpacing(3)
            for axis, box in enumerate(boxes):
                box.setMinimumWidth(50)
                box.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
                box.setToolTip(f"{label.split()[0]} {AXES[axis]}. The mouse wheel steps it.")
                box.valueChanged.connect(lambda _, a=axis, run=action: run(a))
                row.addWidget(box)
            form.addRow(label, row)
        self.uniform = QCheckBox("Keep proportions")
        self.uniform.setChecked(True)
        form.addRow("", self.uniform)
        row = QHBoxLayout()
        row.setSpacing(3)
        for axis, name in enumerate(AXES):
            row.addWidget(button(name, lambda a=axis: self._mirror(a), tip=f"Mirror along {name}"))
        form.addRow("Mirror", row)
        self.size = QLabel()
        form.addRow("Size", self.size)
        self.own = button("Settings for this object…", self.settings_requested.emit,
                          tip="Walls, infill, supports and more for this object only (O)")
        form.addRow(self.own)
        self.own_note = hint()
        form.addRow(self.own_note)
        form.addRow(button("Reset rotation and scale", self._reset))
        column.addWidget(self.fields)
        column.addStretch()

        self.new_toolhead.currentIndexChanged.connect(self._set_default)
        document.changed.connect(self.refresh)
        document.selection_changed.connect(self.refresh)
        self.refresh()

    def set_toolheads(self, count: int) -> None:
        """Offer a toolhead choice only where the printer has more than one."""
        self.new_label.setVisible(count > 1)
        self.new_toolhead.setVisible(count > 1)
        self.form.setRowVisible(self.toolhead, count > 1)
        self.refresh()

    def set_default_toolhead(self, toolhead: int) -> None:
        self.new_toolhead.setCurrentIndex(toolhead - 1)

    def _set_default(self, index: int) -> None:
        self.default_toolhead = index + 1

    def refresh(self) -> None:
        document = self.document
        self._filling = True
        self.list.clear()
        for item in document.plate.objects:
            mark = "   ·   own settings" if item.settings else ""
            single = document.plate.bed.toolheads == 1
            tool = "" if single else f"   ·   T{item.toolhead}"
            entry = QListWidgetItem(f"{item.name}{tool}{mark}")
            entry.setToolTip(item.name)
            self.list.addItem(entry)
        chosen = document.selected
        if chosen in document.plate.objects:
            self.list.setCurrentRow(document.plate.objects.index(chosen))
        else:
            self.list.setCurrentRow(-1)
        self.list.setVisible(bool(document.plate.objects))
        self.fields.setVisible(chosen is not None)
        self.nothing.setVisible(chosen is None)
        self.nothing.setText(
            "Select an object to move, turn or resize it." if document.plate.objects
            else "The plate is empty."
        )
        if chosen:
            self.toolhead.setCurrentIndex(chosen.toolhead - 1)
            self.position[0].setValue(chosen.x)
            self.position[1].setValue(chosen.y)
            for box, value in zip(self.rotation, chosen.rotation, strict=True):
                box.setValue(value)
            for box, value in zip(self.scale, chosen.scale, strict=True):
                box.setValue(value * 100)
            self.size.setText(" × ".join(f"{v:.1f}" for v in chosen.size) + " mm")
            names = ", ".join(
                f"{schema.BY_KEY[k].label.lower()} {v}" for k, v in chosen.settings.items()
                if k in schema.BY_KEY
            )
            self.own_note.setText(f"Own: {names}" if names else "")
            self.own_note.setVisible(bool(names))
        self._filling = False

    def _row_chosen(self, row: int) -> None:
        if not self._filling and 0 <= row < len(self.document.plate.objects):
            self.document.select(self.document.plate.objects[row])

    def _editable(self):
        return None if self._filling else self.document.selected

    def _set_toolhead(self) -> None:
        if item := self._editable():
            with self.document.editing():
                item.toolhead = self.toolhead.currentIndex() + 1

    def _set_position(self, _axis: int) -> None:
        if self._editable():
            self.document.move(self.position[0].value(), self.position[1].value())

    def _set_rotation(self, axis: int) -> None:
        if item := self._editable():
            with self.document.editing():
                turned = list(item.rotation)
                turned[axis] = self.rotation[axis].value()
                item.rotation = tuple(turned)

    def _set_scale(self, axis: int) -> None:
        if item := self._editable():
            value = self.scale[axis].value() / 100
            with self.document.editing():
                if self.uniform.isChecked():
                    ratio = value / item.scale[axis]
                    item.scale = tuple(s * ratio for s in item.scale)
                else:
                    sized = list(item.scale)
                    sized[axis] = value
                    item.scale = tuple(sized)

    def _mirror(self, axis: int) -> None:
        if item := self._editable():
            with self.document.editing():
                item.mirror(axis)

    def _reset(self) -> None:
        if item := self._editable():
            with self.document.editing():
                item.rotation, item.scale = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
                item.mirrored = (False, False, False)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete and self.list.hasFocus():
            self.document.delete()
        else:
            super().keyPressEvent(event)
