"""Adding a printer, or changing a saved one."""

from dataclasses import replace
from urllib.parse import urlsplit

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

from fleetslice import automation, config, discovery
from fleetslice.connectors import CONNECTORS, Filament, PrinterError
from fleetslice.gui.widgets import button, combo, hint, swatch_style
from fleetslice.gui.workers import Workers

SECRET_LABELS = {"octoprint": "API key", "prusalink": "Password", "bambu": "Access code"}
MATERIALS = ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "PLA-CF", "PETG-CF")
_NOT_ENTERED, _EMPTY = "(not entered)", "(empty)"
DEFAULT_MODEL, DEFAULT_NOZZLE = "Snapmaker U1", "0.4"
BAMBU_MODELS = ("Bambu Lab A1 mini", "Bambu Lab P1S", "Bambu Lab P2S")
KIND_HELP = {
    "moonraker": "Snapmaker U1 and other Klipper printers.",
    "octoprint": "A printer run by OctoPrint. Make an API key in OctoPrint's settings.",
    "prusalink": "A Prusa printer with PrusaLink. The user and password are on the printer.",
    "bambu": "Bambu Lab A1 mini, P1S or P2S.",
}
ADDRESS_HELP = "The IP address is shown in the printer's network settings, e.g. 192.168.1.50."
BAMBU_HELP = (
    "On the printer, turn on LAN Only mode and then Developer Mode, and read the access code "
    "there. Toolheads are the AMS slots in order, or the external spool."
)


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

        self.found: list[discovery.Found] = []
        if not self.editing:
            self.find_button = button("Find printers on my network", self.find_printers)
            self.found_list = combo()
            self.found_list.setVisible(False)
            self.found_list.activated.connect(self._use_found)
            form.addRow(self.find_button)
            form.addRow(self.found_list)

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
        self.kind_help = hint()
        form.addRow("", self.kind_help)
        form.addRow("Address", self.address)
        self.address.setToolTip(ADDRESS_HELP)
        form.addRow("", hint(ADDRESS_HELP))
        self.serial = QLineEdit(placeholderText="printed on the printer and shown in its settings")
        form.addRow("Serial number", self.serial)
        form.addRow("User", self.user)
        form.addRow(self.secret_label, self.secret)
        self.model = combo((DEFAULT_MODEL, *BAMBU_MODELS))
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
        self.bambu_help = hint(BAMBU_HELP)
        column.addWidget(self.bambu_help)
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
            self.serial.setText(self.old.serial or "")
            self.model.setCurrentText(self.old.model or "")
            self.nozzles.setText(", ".join(f"{n:g}" for n in self.old.nozzles))
        self.kind.currentTextChanged.connect(lambda _: self._kind_changed())
        self._kind_changed()

    def find_printers(self) -> None:
        """Look for printers on this network, then offer the ones that are not saved yet."""
        self.find_button.setEnabled(False)
        self.found_list.setVisible(False)
        self.message.setText("Looking for printers on this network… (a few seconds)")

        def done(printers: list[discovery.Found]) -> None:
            self.find_button.setEnabled(True)
            try:
                saved = {urlsplit(p.url).hostname for p in config.load().values()}
            except (OSError, ValueError, TypeError):
                saved = set()
            self.found = [p for p in printers if p.host not in saved]
            if not self.found:
                self.message.setText(
                    "No new printer found. Check that it is on and on the same Wi-Fi or "
                    "network as this computer, then try again or type its address. Bambu Lab "
                    "printers must have LAN Only mode on."
                    + (f" {len(printers)} already saved." if printers else "")
                )
                return
            self.found_list.clear()
            self.found_list.addItem(f"Found {len(self.found)}: choose one…")
            self.found_list.addItems([p.label() for p in self.found])
            self.found_list.setVisible(True)
            self.message.setText("Choose a printer to fill in what is known about it.")

        def failed(error: Exception) -> None:
            self.find_button.setEnabled(True)
            self.message.setText(f"The search did not work: {error}")

        self.workers.run(discovery.discover, done, failed)

    def _use_found(self, index: int) -> None:
        if index < 1:
            return
        printer = self.found[index - 1]
        self.kind.setCurrentText(printer.kind)  # clears the secret and sets the model default
        self.address.setText(printer.host)
        if not self.name.text().strip():
            slug = "".join(c if c.isalnum() else "-" for c in (printer.name or printer.kind))
            self.name.setText(slug.strip("-").lower() or printer.kind)
        if printer.serial:
            self.serial.setText(printer.serial)
        if printer.model:
            self.model.setCurrentText(printer.model)
        need = {"bambu": "its access code", "octoprint": "its API key",
                "prusalink": "its user and password"}.get(printer.kind)
        self.message.setText(
            f"Filled in {printer.label()}."
            + (f" Now enter {need}, then Save." if need else " Press Save to test and add it.")
        )

    def _kind_changed(self) -> None:
        kind = self.kind.currentText()
        self.secret.clear()
        self.form.setRowVisible(self.user, kind == "prusalink")
        self.form.setRowVisible(self.serial, kind == "bambu")
        self.bambu_help.setVisible(kind == "bambu")
        self.kind_help.setText(KIND_HELP.get(kind, ""))
        self.form.setRowVisible(self.secret, kind in SECRET_LABELS)
        self.secret_label.setText(SECRET_LABELS.get(kind, "Secret"))
        kept = self.old and self.old.kind == kind and self.old.secret
        self.secret.setPlaceholderText("unchanged" if kept else "")
        if not self.old:  # other kinds of printer are unlikely to be a U1
            self.model.setCurrentText(DEFAULT_MODEL if kind == "moonraker" else "")
            self.nozzles.setText(DEFAULT_NOZZLE if kind in ("moonraker", "bambu") else "")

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
        secret = typed = self.secret.text().strip() or None
        serial = (self.serial.text().strip().upper() or None) if kind == "bambu" else None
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
        if kind == "bambu":
            if not serial:
                self.message.setText("bambu needs the printer's serial number.")
                return
            if self.model.currentText().strip() not in BAMBU_MODELS:
                self.message.setText("Choose the Bambu Lab model.")
                return
        details = {
            "model": self.model.currentText().strip() or None,
            "nozzles": nozzles,
            "filaments": self._filaments(),
        }
        model = details["model"]
        # Typing a Bambu Lab access code again also reads the printer's certificate anew.
        unchanged = same_place and (user, secret, serial) == (old.username, old.secret, old.serial)
        if unchanged and not (kind == "bambu" and typed):
            self._store(name, replace(old, **details), changed=False)
            return

        def reach() -> config.Printer:
            failures = []
            for url in urls:
                printer = config.Printer(kind, url, user, secret, serial=serial, model=model)
                try:
                    printer = automation.identified(printer)
                    automation.create_connector(printer).status()
                except PrinterError as error:
                    failures.append(str(error))
                else:
                    return printer
            raise PrinterError("\n".join(failures))

        def done(found: config.Printer) -> None:
            self.save_button.setEnabled(True)
            if self.isVisible():
                # Auto-start was agreed for the old connection, not for this one.
                printer = replace(found, **details)
                self._store(name, printer, changed=True)

        def failed(error: Exception) -> None:
            self.save_button.setEnabled(True)
            text = str(error).replace(secret, "•••") if secret else str(error)
            self.message.setText(
                "No answer, so nothing was saved. Check that the printer is on, on the same "
                f"network, and that the address is right.\n{text}"
            )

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
