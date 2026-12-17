"""Adding a printer, or changing a saved one."""

from dataclasses import replace

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from printbridge import automation, config
from printbridge.connectors import CONNECTORS, Filament, PrinterError
from printbridge.gui.widgets import button, combo, hint, swatch_style
from printbridge.gui.workers import Workers

SECRET_LABELS = {"octoprint": "API key", "prusalink": "Password"}
MATERIALS = ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "PLA-CF", "PETG-CF")
_NOT_ENTERED, _EMPTY = "(not entered)", "(empty)"
DEFAULT_MODEL, DEFAULT_NOZZLE = "Snapmaker U1", "0.4"


def parse_nozzles(text: str) -> tuple[float, ...]:
    """"0.4" or "0.4, 0.4, 0.6, 0.4". Raises ValueError."""
    sizes = tuple(float(part) for part in text.replace("/", ",").split(",") if part.strip())
    if not all(0.05 <= size <= 3 for size in sizes) or len(sizes) > 16:
        raise ValueError("nozzle sizes are in mm, such as 0.4")
    return sizes


class PrinterDialog(QDialog):
    """Saves to the config itself once a new or changed connection has answered."""

    def __init__(self, parent=None, name: str | None = None) -> None:
        super().__init__(parent)
        self.old = config.load().get(name) if name else None
        self.editing = name if self.old else None
        self.saved_name: str | None = None
        self.connection_changed = False
        self.workers = Workers(self)
        self.setWindowTitle(f"Edit {name}" if self.editing else "Add a printer")
        self.setMinimumWidth(460)
        column = QVBoxLayout(self)
        form = self.form = QFormLayout()
        column.addLayout(form)

        self.name = QLineEdit(name or "", placeholderText="u1")
        self.name.setReadOnly(bool(self.editing))
        self.kind = combo(tuple(CONNECTORS))
        self.address = QLineEdit(placeholderText="IP address or host name")
        self.user = QLineEdit(placeholderText="maker")
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_label = QLabel()
        form.addRow("Name", self.name)
        form.addRow("Kind", self.kind)
        form.addRow("Address", self.address)
        form.addRow("User", self.user)
        form.addRow(self.secret_label, self.secret)
        self.model = combo((DEFAULT_MODEL,))
        self.model.setEditable(True)
        self.model.setCurrentText(DEFAULT_MODEL)
        self.nozzles = QLineEdit(DEFAULT_NOZZLE, placeholderText="0.4, or one per toolhead")
        form.addRow("Model", self.model)
        form.addRow("Nozzles (mm)", self.nozzles)

        self.materials, self.swatches, self.colours = [], [], []
        entered = self.old.filaments if self.old else ()
        for head in range(4):
            held = entered[head] if head < len(entered) else None
            material = combo((_NOT_ENTERED, _EMPTY, *MATERIALS))
            material.setEditable(True)
            material.setCurrentText(
                _NOT_ENTERED if held is None else held.material or _EMPTY
            )
            swatch = button("Colour", lambda h=head: self._choose_colour(h))
            self.materials.append(material)
            self.swatches.append(swatch)
            self.colours.append(held.colour if held else None)
            row = QHBoxLayout()
            row.addWidget(material, 1)
            row.addWidget(swatch)
            form.addRow(f"Toolhead {head + 1}", row)
            self._paint(head)
        column.addWidget(hint(
            "The queue only gives a job to a printer whose model, nozzle and material match. "
            "What the printer reports about its filament wins over what is entered here."
        ))
        self.message = hint()
        column.addWidget(self.message)
        buttons = QDialogButtonBox()
        self.save_button = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

        if self.old:
            self.kind.setCurrentText(self.old.kind)
            self.address.setText(self.old.url)
            self.user.setText(self.old.username or "")
            self.model.setCurrentText(self.old.model or "")
            self.nozzles.setText(", ".join(f"{n:g}" for n in self.old.nozzles))
        self.kind.currentTextChanged.connect(lambda _: self._kind_changed())
        self._kind_changed()

    def _kind_changed(self) -> None:
        kind = self.kind.currentText()
        self.secret.clear()
        self.form.setRowVisible(self.user, kind == "prusalink")
        self.form.setRowVisible(self.secret, kind in SECRET_LABELS)
        self.secret_label.setText(SECRET_LABELS.get(kind, "Secret"))
        kept = self.old and self.old.kind == kind and self.old.secret
        self.secret.setPlaceholderText("unchanged" if kept else "")
        if not self.old:  # other kinds of printer are unlikely to be a U1
            self.model.setCurrentText(DEFAULT_MODEL if kind == "moonraker" else "")
            self.nozzles.setText(DEFAULT_NOZZLE if kind == "moonraker" else "")

    def _choose_colour(self, head: int) -> None:
        start = QColor(self.colours[head] or "#ffffff")
        colour = QColorDialog.getColor(start, self)
        if colour.isValid():
            self.colours[head] = colour.name().upper()
            self._paint(head)

    def _paint(self, head: int) -> None:
        colour = self.colours[head]
        self.swatches[head].setStyleSheet(swatch_style(colour) if colour else "")

    def _filaments(self) -> tuple[Filament | None, ...]:
        found: list[Filament | None] = []
        for material, colour in zip(self.materials, self.colours, strict=True):
            text = material.currentText().strip()
            if text in ("", _NOT_ENTERED):
                found.append(None)
            elif text == _EMPTY:
                found.append(Filament())
            else:
                found.append(Filament(text, colour))
        return tuple(found) if any(item is not None for item in found) else ()

    def save(self) -> None:
        name, address = self.name.text().strip(), self.address.text().strip()
        kind = self.kind.currentText()
        user = (self.user.text().strip() or None) if kind == "prusalink" else None
        secret = self.secret.text().strip() or None
        if not (name and address):
            self.message.setText("Give the printer a name and an address.")
            return
        try:
            taken = not self.editing and name in config.load()
        except (OSError, ValueError, TypeError) as error:
            self.message.setText(f"Cannot read the saved printers: {type(error).__name__}")
            return
        if taken:
            self.message.setText(f"There is already a printer called {name}.")
            return
        try:
            nozzles = parse_nozzles(self.nozzles.text())
            urls = automation.candidate_urls(address, kind)
        except (ValueError, PrinterError) as error:
            self.message.setText(str(error))
            return
        old = self.old
        same_place = bool(old) and old.kind == kind and address.rstrip("/") == old.url
        if kind not in SECRET_LABELS:
            secret = None
        elif secret is None and same_place:
            secret = old.secret  # never carried over to another address
        if kind in SECRET_LABELS and not secret:
            self.message.setText(f"{kind} needs its {SECRET_LABELS[kind]}.")
            return
        details = {
            "model": self.model.currentText().strip() or None,
            "nozzles": nozzles,
            "filaments": self._filaments(),
        }
        if same_place and (user, secret) == (old.username, old.secret):
            self._store(name, replace(old, **details), changed=False)
            return

        def reach() -> str:
            failures = []
            for url in urls:
                try:
                    automation.create_connector(config.Printer(kind, url, user, secret)).status()
                except PrinterError as error:
                    failures.append(str(error))
                else:
                    return url
            raise PrinterError("\n".join(failures))

        def done(url: str) -> None:
            self.save_button.setEnabled(True)
            if self.isVisible():
                # Auto-start was agreed for the old connection, not for this one.
                printer = config.Printer(kind, url, user, secret, **details)
                self._store(name, printer, changed=True)

        def failed(error: Exception) -> None:
            self.save_button.setEnabled(True)
            text = str(error).replace(secret, "•••") if secret else str(error)
            self.message.setText(f"No answer, so nothing was saved.\n{text}")

        self.save_button.setEnabled(False)
        self.message.setText(f"Testing {address}…")
        self.workers.run(reach, done, failed)

    def _store(self, name: str, printer: config.Printer, *, changed: bool) -> None:
        try:
            current = config.load().get(name)
            if not changed and current:  # auto-start may have been turned off meanwhile
                printer = replace(printer, auto_start=current.auto_start)
            config.save(config.load() | {name: printer})
        except (OSError, ValueError, TypeError) as error:
            self.message.setText(f"Could not save: {type(error).__name__}")
            return
        self.saved_name, self.connection_changed = name, changed
        self.accept()
