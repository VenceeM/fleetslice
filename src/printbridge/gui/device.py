"""The Device tab: saved printers, status, upload and folder watching.

Printers are contacted only when a button here is pressed (and by a folder watch the user
started), always from a worker thread, and nothing here starts a print.
"""

import shutil
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from printbridge import automation, config
from printbridge.connectors import (
    CONNECTORS,
    FileOnPrinter,
    PrinterError,
    PrintStarted,
    Status,
)
from printbridge.gui.slicing import Result
from printbridge.gui.widgets import button, combo, heading, hint
from printbridge.gui.workers import Workers

_SECRET_LABELS = {"octoprint": "API key", "prusalink": "Password"}
_NAME_ROLE = Qt.ItemDataRole.UserRole


def redact(text: str, secret: str | None) -> str:
    return text.replace(secret, "•••") if secret else text


def status_text(status: Status) -> str:
    lines = [f"State: {status.state}"]
    if status.filename:
        lines.append(f"File: {status.filename} ({status.progress:.0%})")
    lines += [f"{t.name}: {t.actual:.1f} / {t.target:.0f} °C" for t in status.temperatures]
    return "\n".join(lines)


class DevicePage(QWidget):
    watch_event = Signal(str)
    watch_ended = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.result: Result | None = None
        self.workers = Workers(self)
        self._stop: threading.Event | None = None
        self._busy = False
        page = QHBoxLayout(self)
        page.setContentsMargins(16, 12, 16, 12)
        page.setSpacing(20)

        left = QVBoxLayout()
        left.addWidget(heading("Printers"))
        self.printers = QListWidget()
        self.printers.currentItemChanged.connect(lambda *_: self._selection())
        left.addWidget(self.printers, 1)
        self.remove_button = button("Remove printer", self._remove)
        left.addWidget(self.remove_button)
        left.addWidget(heading("Add a printer"))
        form = QFormLayout()
        self.name = QLineEdit(placeholderText="u1")
        self.kind = combo(tuple(CONNECTORS))
        self.address = QLineEdit(placeholderText="IP address or host name")
        self.user = QLineEdit(placeholderText="maker")
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_label = QLabel("API key")
        form.addRow("Name", self.name)
        form.addRow("Kind", self.kind)
        form.addRow("Address", self.address)
        self.user_label = QLabel("User")
        form.addRow(self.user_label, self.user)
        form.addRow(self.secret_label, self.secret)
        self.form = form
        left.addLayout(form)
        self.add_button = button("Test and save", self._add)
        left.addWidget(self.add_button)
        left.addWidget(hint("Saving contacts the address once to check that it answers."))
        holder = QWidget()
        holder.setLayout(left)
        holder.setFixedWidth(360)
        page.addWidget(holder)

        right = QVBoxLayout()
        right.addWidget(heading("Status"))
        self.status_button = button("Get status", self._status)
        right.addWidget(self.status_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.status = QLabel("Not asked yet. Nothing is polled in the background.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        right.addWidget(self.status)

        right.addWidget(heading("Upload"))
        right.addWidget(hint("Stores the sliced G-code on the printer. It does not start a print."))
        self.file_name = QLineEdit(placeholderText="File name on the printer")
        right.addWidget(self.file_name)
        self.upload_button = button("Upload G-code…", self._upload, "primary")
        right.addWidget(self.upload_button, 0, Qt.AlignmentFlag.AlignLeft)

        right.addWidget(heading("Watch a folder"))
        right.addWidget(hint(
            "Uploads G-code that appears or changes in a folder, without printing it. "
            "Files already there are left alone."
        ))
        row = QHBoxLayout()
        self.folder = QLineEdit(placeholderText="Folder")
        row.addWidget(self.folder, 1)
        self.browse_button = button("Choose…", self._choose_folder)
        row.addWidget(self.browse_button)
        self.watch_button = button("Start watching", self._toggle_watch)
        row.addWidget(self.watch_button)
        right.addLayout(row)
        right.addWidget(heading("Activity"))
        self.log = QListWidget()
        self.log.setWordWrap(True)
        right.addWidget(self.log, 1)
        page.addLayout(right, 1)

        self.kind.currentTextChanged.connect(lambda _: self._kind_changed())
        self.folder.textChanged.connect(lambda _: self._update())
        self.watch_event.connect(self.note)
        self.watch_ended.connect(self._watch_ended)
        self._kind_changed()
        self.reload()

    def note(self, text: str) -> None:
        self.log.addItem(f"{time.strftime('%H:%M:%S')}  {text}")
        self.log.scrollToBottom()

    def set_result(self, result: Result | None) -> None:
        self.result = result
        self.file_name.setText(result.name if result else "")
        self._update()

    # Saved printers

    def reload(self, chosen: str | None = None) -> None:
        chosen = chosen or self.chosen()
        try:
            saved = config.load()
        except (OSError, ValueError, TypeError) as error:
            saved = {}
            self.note(f"Cannot read the saved printers: {type(error).__name__}")
        self.printers.clear()
        for name, printer in saved.items():
            item = QListWidgetItem(f"{name}\n{printer.kind} · {printer.url}")
            item.setData(_NAME_ROLE, name)
            self.printers.addItem(item)
            if name == chosen or len(saved) == 1:
                self.printers.setCurrentItem(item)
        self._update()

    def chosen(self) -> str | None:
        item = self.printers.currentItem()
        return item.data(_NAME_ROLE) if item else None

    def _selection(self) -> None:
        self.status.setText("Not asked yet. Nothing is polled in the background.")
        self._update()

    def _update(self) -> None:
        ready = self.chosen() is not None and not self._busy
        watching = self._stop is not None
        self.status_button.setEnabled(ready)
        self.upload_button.setEnabled(ready and self.result is not None)
        self.upload_button.setToolTip("" if self.result else "Slice the plate first")
        self.remove_button.setEnabled(ready and not watching)
        self.add_button.setEnabled(not self._busy)
        self.watch_button.setEnabled(watching or (ready and bool(self.folder.text().strip())))
        self.watch_button.setText("Stop watching" if watching else "Start watching")
        self.folder.setEnabled(not watching)
        self.browse_button.setEnabled(not watching)

    def _kind_changed(self) -> None:
        kind = self.kind.currentText()
        self.secret.clear()
        self.form.setRowVisible(self.user, kind == "prusalink")
        self.form.setRowVisible(self.secret, kind in _SECRET_LABELS)
        self.secret_label.setText(_SECRET_LABELS.get(kind, "Secret"))

    # Network actions

    def _start(self, what: str, work, done, secret: str | None = None, on_fail=None) -> None:
        self._busy = True
        self.note(f"{what}…")
        self._update()

        def finished(value: object) -> None:
            self._busy = False
            done(value)
            self._update()

        def failed(error: Exception) -> None:
            self._busy = False
            self.note(f"{what} failed: {redact(str(error), secret)}")
            if on_fail:
                on_fail()
            self._update()

        self.workers.run(work, finished, failed)

    def _add(self) -> None:
        name, address = self.name.text().strip(), self.address.text().strip()
        kind = self.kind.currentText()
        secret = self.secret.text().strip() or None
        user = (self.user.text().strip() or None) if kind == "prusalink" else None
        if not (name and address):
            self.note("Give the printer a name and an address.")
            return
        if kind in _SECRET_LABELS and not secret:
            self.note(f"{kind} needs its {_SECRET_LABELS[kind]}.")
            return

        def done(_: object) -> None:
            self.note(f"Saved {name}.")
            self.secret.clear()
            self.reload(name)

        self._start(
            f"Testing {name}",
            lambda: automation.add_printer(
                name, address, kind, username=user, secret=secret if kind != "moonraker" else None
            ),
            done,
            secret,
        )

    def _remove(self) -> None:
        name = self.chosen()
        answer = QMessageBox.question(self, "Remove printer", f"Forget the printer “{name}”?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            saved = config.load()
            saved.pop(name, None)
            config.save(saved)
        except (OSError, ValueError, TypeError) as error:
            self.note(f"Could not remove it: {type(error).__name__}")
        self.reload()

    def _secret_of(self, name: str) -> str | None:
        printer = config.load().get(name)
        return printer.secret if printer else None

    def _status(self) -> None:
        name = self.chosen()
        self.status.setText("Asking…")

        def done(status: Status) -> None:
            if self.chosen() == name:
                self.status.setText(status_text(status))
            self.note(f"{name}: {status.state}")

        try:
            secret = self._secret_of(name)
            connector = automation.connect(name)
        except (PrinterError, OSError, ValueError, TypeError) as error:
            self.status.setText("No answer.")
            self.note(str(error))
            return

        def failed() -> None:
            if self.chosen() == name:
                self.status.setText("No answer. See Activity below.")

        self._start(f"Asking {name}", connector.status, done, secret, failed)

    def upload_name(self) -> str:
        name = Path(self.file_name.text().strip()).name
        if not name:
            return ""
        return name if name.lower().endswith(".gcode") else f"{name}.gcode"

    def _upload(self, overwrite: bool = False) -> None:
        name, file_name = self.chosen(), self.upload_name()
        if not (name and file_name and self.result):
            self.note("Choose a printer and give the file a name.")
            return
        try:
            url = config.load()[name].url
            secret = self._secret_of(name)
            connector = automation.connect(name)
            # A private copy: the slice may be discarded while the upload is running.
            staging = tempfile.TemporaryDirectory(prefix="printbridge-upload-")
            copy = Path(staging.name) / file_name
            shutil.copyfile(self.result.gcode, copy)
        except (PrinterError, OSError, ValueError, TypeError, KeyError) as error:
            self.note(f"Cannot upload: {error}")
            return
        question = (
            f"Replace {file_name} on {name}?" if overwrite
            else f"Upload {file_name} to {name} ({url})?"
        )
        answer = QMessageBox.question(
            self, "Upload G-code",
            f"{question}\n\nThe file is stored on the printer. No print is started.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            staging.cleanup()
            return

        sliced = self.result

        def work() -> tuple[str, str]:
            try:
                return "sent", connector.upload(copy, overwrite=overwrite)
            except FileOnPrinter as error:
                return "exists", str(error)
            except PrintStarted as error:
                return "started", str(error)
            finally:
                staging.cleanup()

        def done(outcome: tuple[str, str]) -> None:
            kind, detail = outcome
            if kind == "sent":
                self.note(f"Uploaded {detail} to {name}. Start it at the printer when ready.")
            elif kind == "exists":
                self.note(f"{file_name} is already on {name}.")
                # Only offer to replace it with what was asked for in the first place.
                unchanged = (self.result, self.chosen(), self.upload_name()) == (
                    sliced, name, file_name,
                )
                if not overwrite and unchanged:
                    self._upload(overwrite=True)
            else:
                self.note(detail)
                QMessageBox.critical(self, "Print started", detail)

        self._start(f"Uploading {file_name} to {name}", work, done, secret)

    # Folder watching

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Folder to watch", self.folder.text())
        if path:
            self.folder.setText(path)

    def _toggle_watch(self) -> None:
        if self._stop:
            self.stop_watching()
            return
        name, folder = self.chosen(), Path(self.folder.text().strip()).expanduser()
        answer = QMessageBox.question(
            self, "Watch folder",
            f"Upload new G-code from\n{folder}\nto {name} until stopped?\n\nNo print is started.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.start_watching(name, folder)

    def start_watching(self, name: str, folder: Path, **options: float) -> None:
        try:
            secret = self._secret_of(name)
            watcher = automation.Watcher(folder, name, automation.connect(name), **options)
        except (PrinterError, OSError, ValueError, TypeError) as error:
            self.note(f"Cannot watch: {error}")
            return
        stop = self._stop = threading.Event()

        def report(event: automation.WatchEvent) -> None:
            self.watch_event.emit(f"{event.path.name}: {redact(event.message, secret)}")

        def run() -> None:
            try:
                automation.watch(watcher, report, stop=stop)
            except Exception as error:  # shown in the log instead of ending silently
                self.watch_event.emit(f"Watching failed: {redact(str(error), secret)}")
            finally:
                if not stop.is_set():
                    self.watch_ended.emit()

        threading.Thread(target=run, daemon=True).start()
        self.note(f"Watching {watcher.folder} for {name}.")
        self._update()

    def stop_watching(self) -> None:
        if self._stop:
            self._stop.set()
            self._stop = None
            self.note("Stopped watching. An upload already under way will finish.")
            self._update()

    def _watch_ended(self) -> None:
        self._stop = None
        self.note("Watching ended.")
        self._update()
