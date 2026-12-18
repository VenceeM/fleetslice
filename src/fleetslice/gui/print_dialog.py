"""One guided window for printing the sliced plate: pick a printer, check it, send the file."""

import shutil
import tempfile
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from fleetslice import config, fleet, package
from fleetslice.connectors import IDLE_STATES, FileOnPrinter, PrinterError, PrintStarted
from fleetslice.gui.monitor import redact_all
from fleetslice.gui.printer_card import _STATE_NAMES
from fleetslice.gui.slicing import Result
from fleetslice.gui.widgets import combo, hint
from fleetslice.gui.workers import Workers


def filament_advice(needs: list[str], loaded, bambu: bool) -> tuple[str, bool]:
    """What to tell about the slots, and whether the printer holds the material at all.

    needs are the materials the plate was sliced for; loaded is what the printer reports.
    """
    wanted = {material.strip().upper() for material in needs if material}
    word = "Slot" if bambu else "Toolhead"
    held = [(i + 1, (f.material or "").upper()) for i, f in enumerate(loaded)]
    if not wanted or not held:
        return ("The printer did not say what filament it holds. Check it yourself before "
                "you start.", True)
    names = ", ".join(sorted(wanted))
    right = [str(n) for n, material in held if material in wanted]
    lines = [f"{word} {n}: {material or 'empty or unknown'}" for n, material in held]
    if not right:
        return (f"This plate is for {names}, but none of the printer's filament is {names}.\n"
                + "\n".join(lines), False)
    where = f"{word.lower()}{'s' if len(right) > 1 else ''} {', '.join(right)}"
    return (f"This plate is for {names}. Use {where} on the printer.\n" + "\n".join(lines), True)


class PrintDialog(QDialog):
    def __init__(self, window, result: Result, needs: list[str]) -> None:
        super().__init__(window)
        self.window_ = window
        self.result, self.needs = result, needs
        self.snapshot: fleet.Snapshot | None = None
        self.workers = Workers(self)
        self.setWindowTitle("Print this plate")
        self.setMinimumWidth(460)
        column = QVBoxLayout(self)
        column.addWidget(QLabel(f"<b>{result.name}</b>"))
        try:
            self.printers = config.load()
        except (OSError, ValueError, TypeError):
            self.printers = {}
        if not self.printers:
            column.addWidget(hint(
                "No printer is saved yet. Close this, open Device, press Add printer… "
                "(it can look for printers on your network), and come back."
            ))
        self.printer = combo(tuple(self.printers))
        column.addWidget(QLabel("Printer"))
        column.addWidget(self.printer)
        self.state = QLabel()
        self.state.setWordWrap(True)
        column.addWidget(self.state)
        self.filament = QLabel()
        self.filament.setWordWrap(True)
        column.addWidget(self.filament)
        self.clear = QCheckBox("The bed is empty and the right plate is on it")
        column.addWidget(self.clear)
        self.next_steps = hint()
        column.addWidget(self.next_steps)
        self.message = hint()
        column.addWidget(self.message)
        buttons = QDialogButtonBox()
        self.send_button = buttons.addButton(
            "Send to printer", QDialogButtonBox.ButtonRole.ActionRole
        )
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.send_button.clicked.connect(self.send)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)
        self.clear.toggled.connect(lambda _: self._update())
        self.printer.currentTextChanged.connect(lambda _: self.check())
        self.check()

    def current(self) -> tuple[str, config.Printer] | None:
        name = self.printer.currentText()
        return (name, self.printers[name]) if name in self.printers else None

    def check(self) -> None:
        """Ask the printer how it is, and what it holds."""
        self.snapshot = None
        self.filament.setText("")
        self.next_steps.setText("")
        chosen = self.current()
        if not chosen:
            self.state.setText("")
            self._update()
            return
        name, printer = chosen
        self.state.setText(f"Checking {name}…")
        self._update()
        connect = self.window_.device.monitor.connect_printer

        def done(snapshot: fleet.Snapshot) -> None:
            if self.current() and self.current()[0] == name:
                self.snapshot = snapshot
                self._show(name, printer, snapshot)

        self.workers.run(
            lambda: fleet.probe(name, printer, connect), done,
            lambda error: self.state.setText(redact_all(str(error))),
        )

    def _show(self, name: str, printer: config.Printer, snapshot: fleet.Snapshot) -> None:
        bambu = printer.kind == "bambu"
        if snapshot.status is None:
            self.state.setText(
                f"{name} did not answer ({redact_all(snapshot.error or 'no reply')}). "
                "Check that it is on and on the same network."
            )
        else:
            self.state.setText(f"{name} is {_STATE_NAMES.get(snapshot.state, snapshot.state)}.")
            advice, _ = filament_advice(self.needs, snapshot.filaments, bambu)
            self.filament.setText(advice)
            self.filament.setMinimumHeight(self.filament.fontMetrics().lineSpacing()
                                           * (advice.count("\n") + 2))
            where = "the printer's screen"
            self.next_steps.setText(
                f"After sending: on {where}, open the file list, choose “{self._remote()}”, "
                + ("pick the filament slot named above, " if bambu else "")
                + "and start it. Watch the first layer."
            )
        self._update()
        self.adjustSize()

    def _remote(self) -> str:
        return Path(self.result.name).name

    def _problem(self) -> str:
        chosen = self.current()
        if not chosen:
            return "Choose a printer."
        _, printer = chosen
        if (package.is_package(self.result.gcode)) != (printer.kind == "bambu"):
            return "This plate was sliced for another kind of printer. Slice it again for this one."
        if self.snapshot is None:
            return "Checking the printer…"
        if self.snapshot.status is None:
            return "The printer did not answer."
        if self.snapshot.state not in IDLE_STATES:
            shown = _STATE_NAMES.get(self.snapshot.state, self.snapshot.state)
            return f"The printer is {shown}; wait until it is idle."
        _, usable = filament_advice(self.needs, self.snapshot.filaments, printer.kind == "bambu")
        if not usable:
            return "Load the filament this plate is sliced for first."
        if not self.clear.isChecked():
            return "Tick the box once the bed is empty."
        return ""

    def _update(self) -> None:
        problem = self._problem()
        self.send_button.setEnabled(not problem)
        self.message.setText(problem)

    def send(self, overwrite: bool = False) -> None:
        chosen = self.current()
        if not chosen or self._problem():
            return
        name, printer = chosen
        file_name = self._remote()
        if not file_name.lower().endswith((package.SUFFIX, ".gcode")):
            file_name += package.SUFFIX if package.is_package(self.result.gcode) else ".gcode"
        try:
            staging = tempfile.TemporaryDirectory(prefix="fleetslice-print-")
            copy = Path(staging.name) / file_name
            shutil.copyfile(self.result.gcode, copy)
        except OSError as error:
            self.message.setText(f"Cannot send: {error}")
            return
        connect = self.window_.device.monitor.connect_printer

        def work() -> tuple[str, str]:
            try:
                return "sent", connect(printer).upload(copy, overwrite=overwrite)
            except FileOnPrinter as error:
                return "exists", str(error)
            except PrintStarted as error:
                return "started", str(error)
            finally:
                staging.cleanup()

        def done(outcome: tuple[str, str]) -> None:
            self.send_button.setEnabled(True)
            kind, detail = outcome
            if kind == "sent":
                self.message.setText(
                    f"Sent to {name}. Nothing has started: now start it on the printer."
                )
                self.window_.device.note(f"Uploaded {detail} to {name}. Start it at the printer.")
                self.send_button.setEnabled(False)
            elif kind == "exists":
                ask = QMessageBox.question(
                    self, "Already there", f"{file_name} is already on {name}. Replace it?"
                )
                if ask == QMessageBox.StandardButton.Yes:
                    self.send(overwrite=True)
            else:
                QMessageBox.critical(self, "Print started", detail)

        def failed(error: Exception) -> None:
            self.send_button.setEnabled(True)
            text = redact_all(str(error))
            self.message.setText(f"Not sent: {text}" if isinstance(error, PrinterError)
                                 else f"Not sent: {type(error).__name__}: {text}")

        self.send_button.setEnabled(False)
        self.message.setText(f"Sending to {name}…")
        self.workers.run(work, done, failed)
