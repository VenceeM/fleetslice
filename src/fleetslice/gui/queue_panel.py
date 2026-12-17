"""The print queue: jobs, what needs the user, and history."""

import shutil
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from fleetslice import fleet, inventory, print_queue
from fleetslice.gui import theme, waiting
from fleetslice.gui.printer_dialog import parse_nozzles
from fleetslice.gui.slicing import Result
from fleetslice.gui.widgets import button, heading, hint
from fleetslice.gui.workers import Workers

_ID = Qt.ItemDataRole.UserRole
GCODE_FILTER = "G-code (*.gcode *.gco *.g *.bgcode *.gcode.3mf)"


class AddDialog(QDialog):
    """How often and how urgently; optionally what the file needs, if it does not say."""

    def __init__(self, names: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add to the queue")
        self.setMinimumWidth(420)
        column = QVBoxLayout(self)
        column.addWidget(hint(", ".join(names)))
        form = QFormLayout()
        column.addLayout(form)
        self.copies = QSpinBox(minimum=1, maximum=999)
        self.priority = QSpinBox(minimum=-100, maximum=100)
        self.colour = QCheckBox("Only print with the same filament colours")
        form.addRow("Copies", self.copies)
        form.addRow("Priority (higher first)", self.priority)
        form.addRow("", self.colour)
        column.addWidget(heading("What it needs"))
        column.addWidget(hint("Only for what the file does not say; it cannot be overridden."))
        needs = QFormLayout()
        column.addLayout(needs)
        self.model = QLineEdit(placeholderText="from the file")
        self.nozzle = QLineEdit(placeholderText="from the file")
        needs.addRow("Printer model", self.model)
        needs.addRow("Nozzle (mm)", self.nozzle)
        self.materials = [QLineEdit(placeholderText="from the file") for _ in range(4)]
        for head, edit in enumerate(self.materials, 1):
            needs.addRow(f"Toolhead {head} material", edit)
        self.message = hint()
        column.addWidget(self.message)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

    def _check(self) -> None:
        try:
            self.options()
        except ValueError:
            self.message.setText("Give one nozzle size in mm, such as 0.4.")
        else:
            self.accept()

    def options(self) -> dict:
        nozzle = parse_nozzles(self.nozzle.text())
        if len(nozzle) > 1:
            raise ValueError("one nozzle")
        return {
            "copies": self.copies.value(),
            "priority": self.priority.value(),
            "match_colour": self.colour.isChecked(),
            "model": self.model.text().strip() or None,
            "nozzle": nozzle[0] if nozzle else None,
            "materials": {
                head: edit.text().strip()
                for head, edit in enumerate(self.materials)
                if edit.text().strip()
            },
        }


class QueuePanel(QWidget):
    """Reads and changes the queue file from worker threads; never talks to a printer."""

    note = Signal(str)
    refreshed = Signal(object)  # print_queue.State

    def __init__(self) -> None:
        super().__init__()
        self.workers = Workers(self)
        self.state = print_queue.State()
        self.usage = inventory.Usage()  # spools and print records, read with the queue
        self.snapshots: Mapping[str, fleet.Snapshot] = {}
        self.dispatching = False
        self.result: Result | None = None
        self._reading = self._again = False
        self._shown: dict[QListWidget, list] = {}

        column = QVBoxLayout(self)
        column.setContentsMargins(4, 8, 4, 4)
        self.warning = hint()
        self.warning.setStyleSheet(f"color: {theme.MODIFIED};")
        self.warning.hide()
        column.addWidget(self.warning)

        self.attention_heading = heading("Needs you")
        column.addWidget(self.attention_heading)
        self.attention = self._list(120)
        column.addWidget(self.attention)
        row = QHBoxLayout()
        self.verdicts = [
            button("It printed…", lambda: self.resolve("done")),
            button("It failed…", lambda: self.resolve("failed")),
            button("Queue it again…", lambda: self.resolve("retry")),
        ]
        for widget in self.verdicts:
            row.addWidget(widget)
        self.attention_buttons = QWidget()
        self.attention_buttons.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.attention_buttons)

        column.addWidget(heading("Queue"))
        row = QHBoxLayout()
        self.add_result_button = button("Add sliced plate", self.add_sliced, "primary")
        row.addWidget(self.add_result_button)
        row.addWidget(button("Add G-code files…", self.choose_files))
        column.addLayout(row)
        self.no_jobs = hint("Nothing queued. Slice a plate and press “Add sliced plate”, or "
                            "add G-code files.")
        column.addWidget(self.no_jobs)
        self.jobs = self._list(100)
        column.addWidget(self.jobs, 3)
        row = QHBoxLayout()
        self.retry_button = button("Release hold", self.retry)
        self.remove_button = button("Remove job…", self.remove)
        row.addWidget(self.retry_button)
        row.addWidget(self.remove_button)
        row.addStretch()
        column.addLayout(row)

        column.addWidget(heading("History"))
        self.no_history = hint("Finished and failed prints are listed here.")
        column.addWidget(self.no_history)
        self.history = self._list(60)
        column.addWidget(self.history, 2)
        self.jobs.currentItemChanged.connect(lambda *_: self._update())
        self.attention.currentItemChanged.connect(lambda *_: self._update())
        self._show()

    def _list(self, height: int) -> QListWidget:
        widget = QListWidget()
        widget.setWordWrap(True)
        widget.setMinimumHeight(height)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        widget.setResizeMode(QListWidget.ResizeMode.Adjust)
        return widget

    # Showing

    def reload(self) -> None:
        """Read the queue again, in the background."""
        if self._reading:
            self._again = True
            return
        self._reading = True

        def read() -> tuple:
            queue = print_queue.PrintQueue()
            state = queue.read()
            try:
                return state, queue.inventory.load(), ""
            except (OSError, ValueError, print_queue.QueueError) as error:
                return state, None, f"Cannot read the spools: {error}"

        def done(found: tuple) -> None:
            state, usage, problem = found
            self.state = state
            self.usage = usage or self.usage
            if problem:
                self.note.emit(problem)
            self._finished_reading()
            self._show()
            self.refreshed.emit(state)

        def failed(error: Exception) -> None:
            self._finished_reading()
            self.note.emit(f"Cannot read the queue: {error}")

        self.workers.run(read, done, failed)

    def _finished_reading(self) -> None:
        self._reading = False
        if self._again:
            self._again = False
            self.reload()

    def _fill(self, widget: QListWidget, rows: list[tuple[str, str]]) -> None:
        """rows are (id, text). The selection is kept, and nothing is redrawn if equal."""
        if self._shown.get(widget) == rows:
            return
        self._shown[widget] = rows
        current = widget.currentItem()
        chosen = current.data(_ID) if current else None
        widget.clear()
        for key, text in rows:
            item = QListWidgetItem(text)
            item.setData(_ID, key)
            item.setToolTip(text)
            widget.addItem(item)
            if key == chosen:
                widget.setCurrentItem(item)

    def _show(self) -> None:
        state = self.state
        self.warning.setVisible(bool(state.warning))
        self.warning.setText(f"Warning: {state.warning}. Check what was printed."
                             if state.warning else "")
        attention = [r for r in state.runs if r.state in ("attention", "staged")]
        attention.sort(key=lambda run: run.state != "attention")
        staged = "staged, not started. See “Bed is clear…” on its card."
        self._fill(self.attention, [
            (run.id, f"{run.job_name} on {run.printer}\n"
                     + (run.message if run.state == "attention" else staged))
            for run in attention
        ])
        for widget in (self.attention_heading, self.attention, self.attention_buttons):
            widget.setVisible(bool(attention))
        self._fill(self.jobs, [
            (job.id,
             f"{job.name}\n{job.done}/{job.copies} done · priority {job.priority} · "
             + ", ".join(f"T{t.index + 1} {t.material}" for t in job.tools) + "\n"
             + waiting.reason(job, state, self.snapshots, self.dispatching, self.usage))
            for job in state.ordered()
        ])
        self._fill(self.history, [
            (run.id, f"{time.strftime('%d %b %H:%M', time.localtime(run.changed))}  "
                     f"{run.job_name} on {run.printer}: {run.state} ({run.message})")
            for run in reversed(state.history[-200:])
        ])
        self.no_jobs.setVisible(not state.jobs)
        self.no_history.setVisible(not state.history)
        self._update()

    def set_fleet(self, snapshots: Mapping[str, fleet.Snapshot], dispatching: bool) -> None:
        self.snapshots, self.dispatching = snapshots, dispatching
        self._show()

    def set_result(self, result: Result | None) -> None:
        self.result = result
        self._update()

    def _chosen(self, widget: QListWidget) -> str | None:
        item = widget.currentItem()
        return item.data(_ID) if item else None

    def _update(self) -> None:
        job = self.state.jobs.get(self._chosen(self.jobs))
        self.retry_button.setEnabled(bool(job and job.held))
        self.remove_button.setEnabled(job is not None)
        self.retry_button.setToolTip(
            "Let the queue send this job again" if job and job.held
            else "Select a job that is on hold first."
        )
        self.remove_button.setToolTip("" if job else "Select a job in the list first.")
        for widget in self.verdicts:
            widget.setEnabled(self._chosen(self.attention) is not None)
            widget.setToolTip("" if widget.isEnabled() else "Select an entry above first.")
        self.add_result_button.setEnabled(self.result is not None)
        self.add_result_button.setToolTip("" if self.result else "Slice the plate first")

    # Changing

    def _change(self, work, done_message: str = "") -> None:
        def done(_: object) -> None:
            if done_message:
                self.note.emit(done_message)
            self.reload()

        def failed(error: Exception) -> None:
            self.note.emit(str(error))
            QMessageBox.warning(self, "Queue", str(error))
            self.reload()

        self.workers.run(work, done, failed)

    def add_sliced(self) -> None:
        if not self.result:
            return
        # A private copy under the plate's name: the slice may be discarded meanwhile.
        staging = tempfile.TemporaryDirectory(prefix="fleetslice-add-")
        name = Path(self.result.name).name
        copy = Path(staging.name) / name
        try:
            shutil.copyfile(self.result.gcode, copy)
        except OSError as error:
            staging.cleanup()
            self.note.emit(f"Cannot queue: {error}")
            return
        self.add_files([copy], staging)

    def choose_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "G-code to queue", "", GCODE_FILTER)
        if paths:
            self.add_files([Path(path) for path in paths])

    def add_files(self, paths: list[Path], staging=None) -> None:
        dialog = AddDialog([path.name for path in paths], self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            if staging:
                staging.cleanup()
            return
        options = dialog.options()

        def work() -> None:
            queue, problems = print_queue.PrintQueue(), []
            try:
                for path in paths:
                    try:
                        queue.add(path, **options)
                    except (print_queue.QueueError, OSError) as error:
                        problems.append(str(error))
            finally:
                if staging:
                    staging.cleanup()
            if problems:
                raise print_queue.QueueError("\n".join(problems))

        self._change(work, f"Queued {', '.join(path.name for path in paths)}.")

    def _ask(self, title: str, question: str) -> bool:
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(
            self, title, question, buttons.Yes | buttons.No, buttons.No
        ) == buttons.Yes

    def retry(self) -> None:
        job_id = self._chosen(self.jobs)
        job = self.state.jobs.get(job_id)
        if job and self._ask("Release hold", f"{job.name} is held: {job.held}\n\nLet the queue "
                             "send it to a printer again?"):
            self._change(lambda: print_queue.PrintQueue().retry(job_id))

    def remove(self) -> None:
        job_id = self._chosen(self.jobs)
        job = self.state.jobs.get(job_id)
        if job and self._ask("Remove job", f"Remove {job.name} from the queue?\n\nA file already "
                             "sent to a printer stays there."):
            self._change(lambda: print_queue.PrintQueue().remove(job_id))

    def resolve(self, outcome: str) -> None:
        run_id = self._chosen(self.attention)
        run = self.state.run(run_id)
        if run is None:
            return
        what = {
            "done": "Count this copy as printed? Only if you have the finished part.",
            "failed": "Record this copy as failed? The job is then held until you release it.",
            "retry": "Send this copy back to the queue? Only if it is NOT printing: check the "
                     "printer first, or it may be printed twice.",
        }[outcome]
        if self._ask("Your verdict", f"{run.job_name} on {run.printer}\n\n{what}"):
            self._change(lambda: print_queue.PrintQueue().resolve(run_id, outcome))
