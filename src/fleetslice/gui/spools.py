"""Filament spools: what is left on each, and which printer and toolhead it is loaded in."""

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from fleetslice import inventory, print_queue
from fleetslice.gui.widgets import button, combo, heading, hint
from fleetslice.gui.workers import Workers

_ID = Qt.ItemDataRole.UserRole
MATERIALS = ("PLA", "PETG", "TPU", "ABS", "ASA", "PA", "PC", "PVA")
HEADS = 16  # four AMS units


def _grams(value: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(0)
    box.setRange(0, 100_000)
    box.setSingleStep(50)
    box.setSuffix(" g")
    box.setValue(value)
    return box


class SpoolDialog(QDialog):
    def __init__(
        self, printers: list[str], spool: inventory.Spool | None = None, parent=None
    ) -> None:
        super().__init__(parent)
        self.spool = spool
        self.setWindowTitle("Edit spool" if spool else "Add spool")
        self.setMinimumWidth(380)
        form = QFormLayout(self)
        self.name = QLineEdit(spool.name if spool else "", placeholderText="such as Red PLA")
        form.addRow("Name", self.name)
        self.material = combo(MATERIALS)
        self.material.setEditable(True)
        if spool:
            self.material.setCurrentText(spool.material)
        form.addRow("Material", self.material)
        self.weight = _grams(spool.weight if spool else 1000)
        form.addRow("Filament when full", self.weight)
        self.remaining = _grams(spool.remaining if spool else 1000)
        if not spool:  # a new spool is usually full
            self.weight.valueChanged.connect(self.remaining.setValue)
        form.addRow("Left on it now", self.remaining)
        self.colour = QLineEdit((spool.colour or "") if spool else "",
                                placeholderText="optional, such as #FF0000")
        form.addRow("Colour", self.colour)
        self.price = QDoubleSpinBox()
        self.price.setRange(0, 100_000)
        self.price.setSpecialValueText("the general price")
        if spool and spool.price_per_kg is not None:
            self.price.setValue(spool.price_per_kg)
        form.addRow("Price per kg", self.price)
        self.printer = combo()
        self.printer.addItem("Not loaded", None)
        names = list(printers)
        if spool and spool.printer and spool.printer not in names:
            names.append(spool.printer)  # removed printers must not unload the spool silently
        for name in names:
            self.printer.addItem(name, name)
        if spool and spool.printer:
            self.printer.setCurrentIndex(self.printer.findData(spool.printer))
        form.addRow("Loaded in", self.printer)
        self.head = QSpinBox(minimum=1, maximum=HEADS)
        self.head.setValue(spool.head + 1 if spool else 1)
        self.head.setToolTip("On a Bambu Lab printer, toolhead 1 to 4 are AMS slots 1 to 4.")
        form.addRow("Toolhead", self.head)
        self.printer.currentIndexChanged.connect(
            lambda _: self.head.setEnabled(self.printer.currentData() is not None)
        )
        self.head.setEnabled(self.printer.currentData() is not None)
        self.message = hint("Weights are estimates. Finished prints take their filament off; "
                            "weigh the spool now and then and correct it here.")
        form.addRow(self.message)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _check(self) -> None:
        colour = self.colour.text().strip()
        if not (self.name.text().strip() and self.material.currentText().strip()):
            self.message.setText("Give the spool a name and a material.")
        elif colour and not (len(colour) == 7 and colour[0] == "#" and QColor(colour).isValid()):
            self.message.setText("Write the colour as # and six digits, or leave it empty.")
        else:
            self.accept()

    def values(self) -> dict:
        return {
            "name": self.name.text().strip(),
            "material": self.material.currentText().strip(),
            "weight": self.weight.value(),
            "remaining": self.remaining.value(),
            "colour": self.colour.text().strip() or None,
            "price_per_kg": self.price.value() or None,
        }

    def loaded(self) -> tuple[str | None, int]:
        name = self.printer.currentData()
        return name, self.head.value() - 1 if name else 0


def describe(spool: inventory.Spool) -> str:
    where = (f"in {spool.printer}, toolhead {spool.head + 1}" if spool.printer
             else "not loaded")
    return (f"{spool.name}  ({spool.material})\n"
            f"{spool.remaining:.0f} of {spool.weight:.0f} g left · {where}")


class SpoolPanel(QWidget):
    """Reads come from the queue panel; changes are made on a worker thread."""

    changed = Signal()
    note = Signal(str)

    def __init__(self, printers: Callable[[], list[str]]) -> None:
        super().__init__()
        self.printers = printers
        self.workers = Workers(self)
        self.usage = inventory.Usage()
        self._shown: list = []
        column = QVBoxLayout(self)
        column.setContentsMargins(4, 8, 4, 4)
        column.addWidget(heading("Filament spools"))
        self.empty = hint(
            "No spools yet. Add one and say where it is loaded to see what is left and to be "
            "told when a queued print needs more. This is optional."
        )
        column.addWidget(self.empty)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setMinimumHeight(160)
        self.list.currentItemChanged.connect(lambda *_: self._update())
        self.list.itemDoubleClicked.connect(lambda _: self.edit())
        column.addWidget(self.list, 1)
        self.add_button = button("Add spool…", self.add, "primary")
        self.edit_button = button("Edit or load…", self.edit)
        self.remove_button = button("Remove…", self.remove)
        for widget in (self.add_button, self.edit_button, self.remove_button):
            column.addWidget(widget)
        self.hold = QCheckBox("Hold queued prints a spool cannot finish")
        self.hold.setChecked(True)
        self.hold.clicked.connect(self._set_hold)
        column.addWidget(self.hold)
        column.addWidget(hint("Only for toolheads with a spool loaded here."))
        self._update()

    def show_usage(self, usage: inventory.Usage) -> None:
        self.usage = usage
        self.hold.setChecked(usage.hold_when_low)
        rows = [(spool.id, describe(spool)) for spool in usage.spools.values()]
        self.empty.setVisible(not rows)
        if rows != self._shown:
            self._shown = rows
            chosen = self._chosen()
            self.list.clear()
            for key, text in rows:
                item = QListWidgetItem(text)
                item.setData(_ID, key)
                self.list.addItem(item)
                if key == chosen:
                    self.list.setCurrentItem(item)
        self._update()

    def _chosen(self) -> str | None:
        item = self.list.currentItem()
        return item.data(_ID) if item else None

    def _update(self) -> None:
        for widget in (self.edit_button, self.remove_button):
            widget.setEnabled(self._chosen() is not None)
            widget.setToolTip("" if widget.isEnabled() else "Select a spool first.")

    def _change(self, work: Callable[[inventory.Inventory], object]) -> None:
        def done(_: object) -> None:
            self.changed.emit()

        def failed(error: Exception) -> None:
            self.note.emit(f"Spools not changed: {error}")
            QMessageBox.warning(self, "Spools", str(error))
            self.changed.emit()

        self.workers.run(lambda: work(print_queue.PrintQueue().inventory), done, failed)

    def add(self) -> None:
        dialog = SpoolDialog(self.printers(), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values, (printer, head) = dialog.values(), dialog.loaded()

        def work(store: inventory.Inventory) -> None:
            fields = dict(values)
            spool = store.add(fields.pop("name"), fields.pop("material"),
                              fields.pop("weight"), **fields)
            if printer:
                store.assign(spool.id, printer, head)

        self._change(work)

    def edit(self) -> None:
        spool = self.usage.spools.get(self._chosen())
        if not spool:
            return
        dialog = SpoolDialog(self.printers(), spool, self)
        shown = dialog.values()  # the boxes round, so this is not quite what is stored
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # Only what was changed: a print may have taken filament off meanwhile.
        changes = {k: v for k, v in dialog.values().items() if v != shown[k]}
        printer, head = dialog.loaded()

        def work(store: inventory.Inventory) -> None:
            if changes:
                store.update(spool.id, **changes)
            if (printer, head) != (spool.printer, spool.head if spool.printer else 0):
                store.assign(spool.id, printer, head)

        self._change(work)

    def remove(self) -> None:
        spool = self.usage.spools.get(self._chosen())
        if not spool:
            return
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "Remove spool", f"Remove “{spool.name}”? Past prints are kept in statistics.",
            buttons.Yes | buttons.No, buttons.No,
        )
        if answer == buttons.Yes:
            self._change(lambda store: store.remove(spool.id))

    def _set_hold(self, on: bool) -> None:
        self._change(lambda store: store.set_hold_when_low(on))
