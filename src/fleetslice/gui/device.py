"""The Device tab: a dashboard of the saved printers, the print queue and folder watching.

Printers are contacted only when the user asks: by a button, or after turning on monitoring,
the dispatcher or a folder watch. That happens on worker threads. Prints are started only by
print_queue.Dispatcher, under its safety rules; nothing here sends a start.
"""

import shutil
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fleetslice import automation, config, fleet, package, print_queue
from fleetslice.connectors import FileOnPrinter, PrinterError, PrintStarted
from fleetslice.gui.monitor import Monitor, redact_all
from fleetslice.gui.printer_card import PrinterCard
from fleetslice.gui.printer_dialog import PrinterDialog
from fleetslice.gui.queue_panel import QueuePanel
from fleetslice.gui.slicing import Result
from fleetslice.gui.spools import SpoolPanel
from fleetslice.gui.statistics import StatisticsPanel
from fleetslice.gui.widgets import button, combo, heading, hint, scrolling
from fleetslice.gui.workers import Workers

_CARD_WIDTH = 400


class CardGrid(QWidget):
    """Cards stacked in as many columns as fit, so a tall card does not stretch a row.

    Placed by hand: cards change height as printers answer, and nested layouts did not
    reliably move the cards below.
    """

    def __init__(self) -> None:
        super().__init__()
        self.cards: list[PrinterCard] = []

    def set_cards(self, cards: list[PrinterCard]) -> None:
        for card in cards:
            if card.parentWidget() is not self:
                card.setParent(self)
                card.setFixedWidth(_CARD_WIDTH - 12)
                card.show()
        self.cards = cards
        for card in cards:
            card.fit()
        self.relayout()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.relayout()

    def relayout(self) -> None:
        heights = [0] * max(1, self.width() // _CARD_WIDTH)
        for card in self.cards:
            column = heights.index(min(heights))
            card.move(column * _CARD_WIDTH, heights[column])
            heights[column] += card.height() + 8
        self.setMinimumSize(_CARD_WIDTH - 12, max(heights))


class DevicePage(QWidget):
    watch_event = Signal(str)
    watch_ended = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.result: Result | None = None
        self.workers = Workers(self)
        self.monitor = Monitor(self)
        self.cards: dict[str, PrinterCard] = {}
        self.snapshots: dict[str, fleet.Snapshot] = {}
        self._stop: threading.Event | None = None

        page = QVBoxLayout(self)
        page.setContentsMargins(12, 8, 12, 8)
        bar = QHBoxLayout()
        self.monitor_button = button("Start monitoring", self._toggle_monitoring,
                                     tip="Ask every saved printer for its status, repeatedly")
        self.dispatch_button = button("Start dispatcher", self._toggle_dispatcher,
                                      tip="Send queued jobs to compatible idle printers")
        bar.addWidget(self.monitor_button)
        bar.addWidget(self.dispatch_button)
        self.summary = hint()
        bar.addWidget(self.summary, 1)
        self.add_button = button("Add printer…", self.add_printer, "primary")
        bar.addWidget(self.add_button)
        page.addLayout(bar)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        page.addWidget(splitter, 1)
        self.grid = CardGrid()
        cards_side = QWidget()
        column = QVBoxLayout(cards_side)
        column.setContentsMargins(0, 0, 0, 0)
        self.empty = hint(
            "No printers yet. You only need one here to send files or follow prints; "
            "slicing and exporting work without it.\n\nPress “Add printer…” and have the "
            "printer's IP address ready (shown in its network settings). Nothing is searched "
            "for on your network."
        )
        column.addWidget(self.empty)
        column.addWidget(scrolling(self.grid), 1)
        splitter.addWidget(cards_side)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.queue = QueuePanel()
        self.tabs.addTab(scrolling(self.queue), "Queue")
        self.spools = SpoolPanel(lambda: list(self.printers()))
        self.statistics = StatisticsPanel()
        self._panels = {"Spools": scrolling(self.spools),
                        "Statistics": scrolling(self.statistics)}
        for title, panel in self._panels.items():
            self.tabs.addTab(panel, title)
        self.tabs.addTab(self._watch_tab(), "Folder watch")
        self.log = QListWidget()
        self.log.setWordWrap(True)
        self.tabs.addTab(self.log, "Activity")
        self.tabs.setMinimumWidth(360)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([840, 460])

        self.queue.note.connect(self.note)
        self.queue.refreshed.connect(lambda _: self._show())
        self.queue.refreshed.connect(lambda _: self._show_usage())
        self.spools.changed.connect(self.queue.reload)
        self.spools.note.connect(self.note)
        self.monitor.snapshots.connect(self._seen)
        self.monitor.event.connect(self.note)
        self.monitor.queue_changed.connect(self.queue.reload)
        self.monitor.state_changed.connect(self._state_changed)
        self.watch_event.connect(self.note)
        self.watch_ended.connect(self._watch_ended)
        # Picks up changes made from the command line. Reads the disk only.
        self.disk_timer = QTimer(self, interval=3000)
        self.disk_timer.timeout.connect(self.queue.reload)
        self.reload()
        self._state_changed()

    def show_panel(self, title: str) -> None:
        self.tabs.setCurrentWidget(self._panels[title])

    def _show_usage(self) -> None:
        self.spools.show_usage(self.queue.usage)
        self.statistics.show_records(self.queue.usage.records)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.reload()
        self.queue.reload()
        self.disk_timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.disk_timer.stop()

    def note(self, text: str) -> None:
        self.log.addItem(f"{time.strftime('%H:%M:%S')}  {text}")
        while self.log.count() > 500:
            self.log.takeItem(0)
        self.log.scrollToBottom()
        self.summary.setText(text)
        self.summary.setToolTip(text)

    def set_result(self, result: Result | None) -> None:
        self.result = result
        self.queue.set_result(result)
        for card in self.cards.values():
            card.can_upload = result is not None
            card.update_buttons()

    # Cards

    def printers(self) -> dict[str, config.Printer]:
        try:
            return config.load()
        except (OSError, ValueError, TypeError) as error:
            self.note(f"Cannot read the saved printers: {type(error).__name__}")
            return {}

    def reload(self) -> None:
        saved = self.printers()
        for name in set(self.cards) - set(saved):
            card = self.cards.pop(name)
            card.hide()
            card.deleteLater()
            self.snapshots.pop(name, None)
        for name in saved:
            if name not in self.cards:
                card = self.cards[name] = PrinterCard(name)
                card.can_upload = self.result is not None
                card.refresh.connect(self.check)
                card.camera.connect(self.take_picture)
                card.pause.connect(lambda n: self.control(n, "pause"))
                card.resume.connect(lambda n: self.control(n, "resume"))
                card.cancel.connect(lambda n: self.control(n, "cancel"))
                card.bed_clear.connect(self.mark_bed)
                card.auto_start.connect(self.set_auto_start)
                card.upload.connect(self.upload)
                card.edit.connect(self.edit_printer)
                card.remove.connect(self.remove_printer)
        self.grid.set_cards([self.cards[name] for name in saved])
        self.empty.setVisible(not saved)
        names = list(saved)
        if names != [self.watch_printer.itemText(i) for i in range(self.watch_printer.count())]:
            chosen = self.watch_printer.currentText()
            self.watch_printer.clear()
            self.watch_printer.addItems(names)
            if chosen in names:
                self.watch_printer.setCurrentText(chosen)
        self._show(saved)
        self._update_watch()

    def _show(self, saved: dict[str, config.Printer] | None = None) -> None:
        saved = self.printers() if saved is None else saved
        beds = self.queue.state.beds
        for name, card in self.cards.items():
            if printer := saved.get(name):
                snapshot = self.snapshots.get(name)
                if snapshot and snapshot.printer.url != printer.url:
                    del self.snapshots[name]  # it was seen at another address
                    snapshot = None
                marked = (name in beds and beds[name].url == printer.url
                          and beds[name].fresh())
                card.show_state(printer, snapshot, marked)
        attention = sum(run.state == "attention" for run in self.queue.state.runs)
        needs = f" ({attention} need{'s' if attention == 1 else ''} you)" if attention else ""
        self.tabs.setTabText(0, f"Queue{needs}")

    def _seen(self, found: dict[str, fleet.Snapshot]) -> None:
        saved = self.printers()
        for name, snapshot in found.items():
            if name in saved and snapshot.printer.url == saved[name].url:
                self.snapshots[name] = snapshot
        self.queue.set_fleet(self._with_settings(saved), self.monitor.dispatching)
        self._show(saved)

    def _with_settings(self, saved: dict[str, config.Printer]) -> dict[str, fleet.Snapshot]:
        """Snapshots carrying the settings as they are now, for the waiting reasons."""
        return {
            name: fleet.Snapshot(
                name, saved[name], seen.status, seen.error, seen.filaments, seen.checked
            )
            for name, seen in self.snapshots.items() if name in saved
        }

    def _settings_changed(self) -> None:
        self.reload()
        self.queue.set_fleet(self._with_settings(self.printers()), self.monitor.dispatching)
        self.queue.reload()

    # Monitoring and dispatching

    def _toggle_monitoring(self) -> None:
        self.monitor.set_monitoring(not self.monitor.monitoring)
        self.note("Monitoring the printers." if self.monitor.monitoring else
                  "Stopped monitoring. What is shown may be out of date.")

    def _toggle_dispatcher(self) -> None:
        if self.monitor.dispatching:
            self.monitor.stop_dispatcher()
            self.note("Stopping the dispatcher; transfers under way finish first.")
            return
        saved = self.printers()
        automatic = [name for name, printer in saved.items() if printer.auto_start]
        ready = [n for n in automatic
                 if n in self.queue.state.beds and self.queue.state.beds[n].url == saved[n].url]
        text = ("The dispatcher contacts all saved printers, sends queued files to compatible "
                "idle ones and follows their prints.\n\n")
        if automatic:
            text += (f"It may START PRINTS on: {', '.join(automatic)} (auto-start on), each time "
                     "you have marked the bed clear.")
            if ready:
                text += (f"\n\nAlready marked clear: {', '.join(ready)}. A print may begin there "
                         "at once. Make sure those beds are still empty.")
        else:
            text += "Auto-start is off everywhere, so it will not start any print."
        if self._ask("Start the dispatcher?", text):
            self.monitor.start_dispatcher()

    def _state_changed(self) -> None:
        monitor = self.monitor
        self.monitor_button.setText("Stop monitoring" if monitor.monitoring else "Start monitoring")
        self.dispatch_button.setText(
            "Stopping…" if monitor.stopping else
            "Stop dispatcher" if monitor.dispatching else "Start dispatcher"
        )
        self.dispatch_button.setEnabled(not monitor.stopping)
        self.dispatch_button.setStyleSheet(
            "background: #009688; color: white;"
            if monitor.dispatching and not monitor.stopping else ""
        )
        self.queue.set_fleet(self._with_settings(self.printers()), monitor.dispatching)

    def _ask(self, title: str, question: str) -> bool:
        """A yes or no question that does nothing when dismissed."""
        buttons = QMessageBox.StandardButton
        box = QMessageBox(QMessageBox.Icon.Warning, title, question,
                          buttons.Yes | buttons.No, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(buttons.No)
        return box.exec() == buttons.Yes

    # One printer

    def _on_printer(self, name: str, what: str, work, done=lambda value: None) -> None:
        """Run work(connector) for a printer in the background."""
        card, printer = self.cards.get(name), self.printers().get(name)
        if not card or not printer:
            return
        card.set_busy(True)

        def release() -> None:
            if self.cards.get(name) is card:
                card.set_busy(False)

        def finished(value: object) -> None:
            release()
            done(value)

        def failed(error: Exception) -> None:
            release()
            self.note(f"{name}: {what} failed: {redact_all(str(error))}")

        self.workers.run(
            lambda: work(self.monitor.connect_printer(printer)), finished, failed
        )

    def check(self, name: str) -> None:
        printer = self.printers().get(name)
        card = self.cards.get(name)
        if not printer or not card:
            return
        card.set_busy(True)

        def done(snapshot: fleet.Snapshot) -> None:
            if self.cards.get(name) is card:
                card.set_busy(False)
                self._seen({name: snapshot})
                self.note(f"{name}: {snapshot.error or snapshot.state}")

        self.workers.run(
            lambda: fleet.probe(name, printer, self.monitor.connect_printer),
            done,
            lambda error: self.note(redact_all(str(error))),
        )

    def take_picture(self, name: str) -> None:
        def done(data: bytes | None) -> None:
            if card := self.cards.get(name):
                card.show_picture(data)

        self._on_printer(name, "camera picture", lambda c: c.snapshot(), done)

    def control(self, name: str, action: str) -> None:
        """Pause, resume or cancel the print the user is looking at."""
        snapshot = self.snapshots.get(name)
        if not snapshot or not snapshot.status:
            return
        filename = snapshot.status.filename
        wanted = {"pause": ("printing",), "resume": ("paused",),
                  "cancel": ("printing", "paused")}[action]
        if action == "cancel" and not self._ask(
            "Cancel print",
            f"Cancel the print on {name}?\n\n{filename or 'unnamed file'}\n\n"
            "This cannot be undone.",
        ):
            return

        def work(connector) -> None:
            status = connector.status()
            # Never act on another print than the one shown.
            if status.state not in wanted or status.filename != filename:
                raise PrinterError("the printer is now doing something else; nothing was sent")
            getattr(connector, action)()

        def done(_: object) -> None:
            self.note(f"{name}: {action} sent.")
            self.check(name)

        self._on_printer(name, action, work, done)

    def mark_bed(self, name: str) -> None:
        printer = self.printers().get(name)
        if not printer:
            return
        text = (f"Is the build plate of {name} empty?\n\nLook at the printer itself. Answer Yes "
                "only if the last print and anything else has been taken off the plate.")
        if printer.auto_start:
            text += ("\n\nAuto-start is ON for this printer. If the dispatcher is running, a "
                     "queued print can start moving the printer right after you confirm.")
        if not self._ask("Bed is clear?", text):
            return
        card = self.cards[name]
        card.set_busy(True)

        def release() -> None:
            if self.cards.get(name) is card:
                card.set_busy(False)

        def done(_: object) -> None:
            release()
            self.note(f"{name}: bed marked clear for one print.")
            self.queue.reload()

        def failed(error: Exception) -> None:
            release()
            self.note(f"{name}: not marked: {redact_all(str(error))}")

        connect = self.monitor.connect_printer
        self.workers.run(
            lambda: print_queue.PrintQueue().mark_bed_clear(name, connect), done, failed
        )

    def set_auto_start(self, name: str, on: bool) -> None:
        if on and not self._ask(
            "Turn on auto-start?",
            f"With auto-start on, the dispatcher can START PRINTS on {name} by itself: heating "
            "and moving the printer while you may not be there.\n\nIt only does so after you "
            "press “Bed is clear…” (once per print), while the dispatcher runs and the printer "
            f"is idle. Never leave a printer unattended if that is not safe.\n\nTurn it on for "
            f"{name}?",
        ):
            self._show()
            return
        try:
            if on:  # a mark made earlier was not made with automatic starting in mind
                print_queue.PrintQueue().unmark_bed(name)
            config.update(name, auto_start=on)
        except (OSError, ValueError, TypeError, KeyError, print_queue.QueueError) as error:
            self.note(f"Could not change auto-start: {type(error).__name__}")
        else:
            self.note(f"{name}: auto-start {'on' if on else 'off'}.")
        self._settings_changed()

    def add_printer(self) -> None:
        dialog = PrinterDialog(self)
        if dialog.exec():
            self._forget_bed(dialog.saved_name)  # of an earlier printer with this name
            self.note(f"Saved {dialog.saved_name}.")
            self._settings_changed()
        dialog.deleteLater()

    def edit_printer(self, name: str) -> None:
        dialog = PrinterDialog(self, name)
        if dialog.exec():
            if dialog.connection_changed:
                self._forget_bed(name)
                self.snapshots.pop(name, None)
                self.note(f"Saved {name}. Its connection changed, so auto-start is off.")
            else:
                self.note(f"Saved {name}.")
            self._settings_changed()
        dialog.deleteLater()

    def remove_printer(self, name: str) -> None:
        if not self._ask("Remove printer", f"Forget the printer “{name}”?\n\nA print running "
                         "on it goes on; the queue can then no longer follow it."):
            return
        if self._stop and self.watch_printer.currentText() == name:
            self.stop_watching()
        try:
            saved = config.load()
            saved.pop(name, None)
            config.save(saved)
        except (OSError, ValueError, TypeError) as error:
            self.note(f"Could not remove it: {type(error).__name__}")
        self._forget_bed(name)
        self._settings_changed()

    def _forget_bed(self, name: str) -> None:
        try:
            print_queue.PrintQueue().unmark_bed(name)
        except (OSError, print_queue.QueueError) as error:
            self.note(f"Could not update the queue: {error}")

    # Upload without printing

    def upload(self, name: str) -> None:
        if not self.result:
            return
        printer = self.printers().get(name)
        if not printer:
            return
        # Bambu Lab printers are sliced a .gcode.3mf, all others plain G-code.
        packaged = package.is_package(self.result.gcode)
        if packaged != (printer.kind == "bambu"):
            self.note(f"{name}: the plate was sliced for another kind of printer; slice it "
                      "for this one.")
            return
        suffix = package.SUFFIX if packaged else ".gcode"
        file_name, accepted = QInputDialog.getText(
            self, "Upload G-code", f"File name on {name}:",
            text=self.result.name,
        )
        file_name = Path(file_name.strip()).name
        if accepted and file_name:
            if not file_name.lower().endswith(suffix):
                file_name += suffix
            self._upload(name, file_name)

    def _upload(self, name: str, file_name: str, overwrite: bool = False) -> None:
        printer = self.printers().get(name)
        if not (printer and self.result):
            return
        question = (
            f"Replace {file_name} on {name}?" if overwrite
            else f"Upload {file_name} to {name} ({printer.url})?"
        )
        if not self._ask(
            "Upload G-code", f"{question}\n\nThe file is stored on the printer. "
            "No print is started."
        ):
            return
        try:
            # A private copy: the slice may be discarded while the upload is running.
            staging = tempfile.TemporaryDirectory(prefix="fleetslice-upload-")
            copy = Path(staging.name) / file_name
            shutil.copyfile(self.result.gcode, copy)
        except OSError as error:
            self.note(f"Cannot upload: {error}")
            return
        sliced = self.result

        def work(connector) -> tuple[str, str]:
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
                if not overwrite and self.result is sliced:
                    self._upload(name, file_name, overwrite=True)
            else:
                self.note(detail)
                QMessageBox.critical(self, "Print started", detail)

        self.note(f"Uploading {file_name} to {name}…")
        self._on_printer(name, "upload", work, done)

    # Folder watching

    def _watch_tab(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.addWidget(heading("Watch a folder"))
        column.addWidget(hint(
            "Uploads G-code that appears or changes in a folder, without printing it. "
            "Files already there are left alone."
        ))
        self.watch_printer = combo()
        column.addWidget(self.watch_printer)
        row = QHBoxLayout()
        self.folder = QLineEdit(placeholderText="Folder")
        row.addWidget(self.folder, 1)
        self.browse_button = button("Choose…", self._choose_folder)
        row.addWidget(self.browse_button)
        column.addLayout(row)
        self.watch_button = button("Start watching", self._toggle_watch)
        column.addWidget(self.watch_button, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        self.folder.textChanged.connect(lambda _: self._update_watch())
        return page

    def _update_watch(self) -> None:
        watching = self._stop is not None
        ready = bool(self.watch_printer.currentText() and self.folder.text().strip())
        self.watch_button.setEnabled(watching or ready)
        self.watch_button.setText("Stop watching" if watching else "Start watching")
        for widget in (self.folder, self.browse_button, self.watch_printer):
            widget.setEnabled(not watching)

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Folder to watch", self.folder.text())
        if path:
            self.folder.setText(path)

    def _toggle_watch(self) -> None:
        if self._stop:
            self.stop_watching()
            return
        name, folder = self.watch_printer.currentText(), Path(self.folder.text().strip())
        folder = folder.expanduser()
        if self._ask("Watch folder", f"Upload new G-code from\n{folder}\nto {name} until "
                     "stopped?\n\nNo print is started."):
            self.start_watching(name, folder)

    def start_watching(self, name: str, folder: Path, **options: float) -> None:
        try:
            watcher = automation.Watcher(folder, name, automation.connect(name), **options)
        except (PrinterError, OSError, ValueError, TypeError) as error:
            self.note(f"Cannot watch: {redact_all(str(error))}")
            return
        stop = self._stop = threading.Event()

        def report(event: automation.WatchEvent) -> None:
            self.watch_event.emit(f"{event.path.name}: {redact_all(event.message)}")

        def run() -> None:
            try:
                automation.watch(watcher, report, stop=stop)
            except Exception as error:  # shown in the log instead of ending silently
                self.watch_event.emit(f"Watching failed: {redact_all(str(error))}")
            finally:
                if not stop.is_set():
                    self.watch_ended.emit()

        threading.Thread(target=run, daemon=True).start()
        self.note(f"Watching {watcher.folder} for {name}.")
        self._update_watch()

    def stop_watching(self) -> None:
        if self._stop:
            self._stop.set()
            self._stop = None
            self.note("Stopped watching. An upload already under way will finish.")
            self._update_watch()

    def _watch_ended(self) -> None:
        self._stop = None
        self.note("Watching ended.")
        self._update_watch()

    def shutdown(self) -> None:
        self.disk_timer.stop()
        self.stop_watching()
        self.monitor.shutdown()
