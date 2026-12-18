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
from fleetslice.connectors import (
    IDLE_STATES,
    FileOnPrinter,
    PrinterError,
    PrintStarted,
    Unconfirmed,
)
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
    def __init__(
        self, window, result: Result, needs: list[str], heads: list[int] | None = None
    ) -> None:
        super().__init__(window)
        self.window_ = window
        self.result, self.needs = result, needs
        self.heads = heads or [1]  # the file's filaments in use, numbered from 1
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
        self.slot = combo()
        self.slot_label = QLabel("Take the filament from")
        column.addWidget(self.slot_label)
        column.addWidget(self.slot)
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
        self.start_button = buttons.addButton(
            "Send and start", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.start_button.setToolTip("Sends the file, then starts the print on the printer")
        self.start_button.clicked.connect(lambda: self.send(start=True))
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.send_button.clicked.connect(self.send)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)
        self.clear.toggled.connect(lambda _: self._update())
        self.slot.currentIndexChanged.connect(lambda _: self._update())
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
            self._fill_slots(snapshot, bambu)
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

    def _fill_slots(self, snapshot: fleet.Snapshot, bambu: bool) -> None:
        """Slots of a Bambu printer that hold the plate's material, for a one-filament plate."""
        wanted = {m.strip().upper() for m in self.needs if m}
        self.slot.clear()
        if bambu and len(self.heads) == 1 and wanted:
            for number, held in enumerate(snapshot.filaments, 1):
                if (held.material or "").upper() in wanted:
                    self.slot.addItem(f"Slot {number}: {held.material}", number)
        shown = self.slot.count() > 0
        self.slot.setVisible(shown)
        self.slot_label.setVisible(shown)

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

    def _start_problem(self) -> str:
        chosen = self.current()
        if not chosen or self._problem():
            return "send first"
        if chosen[1].kind == "bambu" and (len(self.heads) > 1 or self.slot.count() == 0):
            return "Choose the filament slot on the printer's screen: this plate needs more " \
                "than one filament, or no slot is known to hold it."
        return ""

    def _update(self) -> None:
        problem = self._problem()
        self.send_button.setEnabled(not problem)
        can_start = not self._start_problem()
        self.start_button.setEnabled(can_start)
        self.message.setText(problem or ("" if can_start else self._start_problem()))

    def _confirm_start(self, name: str, slot: int | None) -> bool:
        where = f"filament from slot {slot}" if slot else "the filament set on the printer"
        box = QMessageBox(
            QMessageBox.Icon.Warning, "Start printing?",
            f"{name} will start printing {self._remote()} now, using {where}.\n\n"
            "Be at the printer: check the bed is clear, and be ready to stop it.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self,
        )
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def send(self, overwrite: bool = False, start: bool = False) -> None:
        chosen = self.current()
        if not chosen or self._problem() or (start and self._start_problem()):
            return
        name, printer = chosen
        slot = self.slot.currentData() if printer.kind == "bambu" and start else None
        if start and not self._confirm_start(name, slot):
            return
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
                connector = connect(printer)
                remote = connector.upload(copy, overwrite=overwrite)
                if not start:
                    return "sent", remote
                if slot is not None:
                    connector.start(remote, slots={self.heads[0]: slot})
                else:
                    connector.start(remote)
                return "started_by_us", remote
            except FileOnPrinter as error:
                return "exists", str(error)
            except PrintStarted as error:
                return "started", str(error)
            except Unconfirmed as error:
                return "unknown", str(error)
            finally:
                staging.cleanup()

        def done(outcome: tuple[str, str]) -> None:
            self._update()
            kind, detail = outcome
            if kind == "sent":
                self.message.setText(
                    f"Sent to {name}. Nothing has started: now start it on the printer."
                )
                self.window_.device.note(f"Uploaded {detail} to {name}. Start it at the printer.")
                self.send_button.setEnabled(False)
            elif kind == "started_by_us":
                self.message.setText(
                    f"Sent, and {name} was told to start. Watch the first layer, and be ready to "
                    "stop it at the printer."
                )
                self.window_.device.note(f"Started {detail} on {name}.")
                self.send_button.setEnabled(False)
                self.start_button.setEnabled(False)
            elif kind == "unknown":
                self.message.setText(f"It is not known whether the print started: {detail} "
                                     "Look at the printer before doing anything else.")
                self.send_button.setEnabled(False)
                self.start_button.setEnabled(False)
            elif kind == "exists":
                ask = QMessageBox.question(
                    self, "Already there", f"{file_name} is already on {name}. Replace it?"
                )
                if ask == QMessageBox.StandardButton.Yes:
                    self.send(overwrite=True, start=start)
            else:
                QMessageBox.critical(self, "Print started", detail)

        def failed(error: Exception) -> None:
            self._update()
            text = redact_all(str(error))
            self.message.setText(f"Not sent: {text}" if isinstance(error, PrinterError)
                                 else f"Not sent: {type(error).__name__}: {text}")

        self.send_button.setEnabled(False)
        self.start_button.setEnabled(False)
        then = ", then starting" if start else ""
        self.message.setText(f"Sending to {name}{then}…")
        self.workers.run(work, done, failed)
