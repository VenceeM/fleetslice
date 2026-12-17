"""One printer on the dashboard."""

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
)

from fleetslice import config, fleet
from fleetslice.gui import theme
from fleetslice.gui.widgets import button, hint, swatch_style

_STATE_COLOURS = {
    "printing": "#009688", "paused": "#ffb74d", "error": "#ef5350", "unreachable": "#ef5350",
    "standby": "#64b5f6", "complete": "#66bb6a", "cancelled": "#9a9aa0",
}
_STATE_NAMES = {"standby": "idle"}


def duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes} min"


def _plain(label: QLabel) -> QLabel:
    # File names, messages and materials come from outside: never read them as markup.
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class PrinterCard(QFrame):
    # Each carries the printer's name.
    refresh = Signal(str)
    camera = Signal(str)
    pause = Signal(str)
    resume = Signal(str)
    cancel = Signal(str)
    bed_clear = Signal(str)
    auto_start = Signal(str, bool)
    upload = Signal(str)
    edit = Signal(str)
    remove = Signal(str)

    def __init__(self, name: str) -> None:
        super().__init__(objectName="card")
        self.name = name
        self.printer: config.Printer | None = None
        self.snapshot: fleet.Snapshot | None = None
        self.busy = False
        self.can_upload = False
        column = QVBoxLayout(self)
        column.setSpacing(5)

        top = QHBoxLayout()
        title = _plain(QLabel(name))
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        top.addWidget(title, 1)
        self.badge = _plain(QLabel())
        top.addWidget(self.badge)
        column.addLayout(top)
        self.about = _plain(hint())
        column.addWidget(self.about)
        self.file = _plain(QLabel())
        self.file.setWordWrap(True)
        column.addWidget(self.file)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        column.addWidget(self.progress)
        self.temperatures = _plain(QLabel())
        self.temperatures.setWordWrap(True)
        column.addWidget(self.temperatures)

        self.heads_grid = QGridLayout()
        self.heads_grid.setHorizontalSpacing(8)
        self.heads: list[tuple[QLabel, QLabel]] = []
        for index in range(4):
            swatch = QLabel(str(index + 1), alignment=Qt.AlignmentFlag.AlignCenter)
            swatch.setFixedSize(20, 20)
            text = _plain(QLabel())
            self.heads_grid.addWidget(swatch, index // 2, index % 2 * 2)
            self.heads_grid.addWidget(text, index // 2, index % 2 * 2 + 1)
            self.heads.append((swatch, text))
        self.heads_grid.setColumnStretch(1, 1)
        self.heads_grid.setColumnStretch(3, 1)
        column.addLayout(self.heads_grid)

        self.picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.picture.hide()
        column.addWidget(self.picture)
        self.note = _plain(hint())
        column.addWidget(self.note)

        def row(*widgets) -> None:
            line = QHBoxLayout()
            line.setSpacing(4)
            for widget in widgets:
                line.addWidget(widget)
            line.addStretch()
            column.addLayout(line)

        self.pause_button = button("Pause", lambda: self.pause.emit(name))
        self.resume_button = button("Resume", lambda: self.resume.emit(name))
        self.cancel_button = button("Cancel print…", lambda: self.cancel.emit(name))
        self.refresh_button = button("Check now", lambda: self.refresh.emit(name),
                                     tip="Contact this printer once and show its status")
        self.camera_button = button("Camera", lambda: self.camera.emit(name),
                                    tip="Ask for one camera picture")
        row(self.refresh_button, self.camera_button, self.pause_button, self.resume_button,
            self.cancel_button)
        self.bed_button = button("Bed is clear…", lambda: self.bed_clear.emit(name), "primary",
                                 "Say that the plate is empty. Needed before each queued start.")
        self.bed_label = _plain(hint())
        self.bed_label.setWordWrap(False)
        row(self.bed_button, self.bed_label)
        self.auto = QCheckBox("Auto-start queued prints")
        self.auto.setToolTip("Let the dispatcher start queued prints here. Asks first.")
        self.auto.clicked.connect(lambda on: self.auto_start.emit(name, on))
        row(self.auto)
        self.upload_button = button("Upload G-code…", lambda: self.upload.emit(name),
                                    tip="Store the sliced plate on the printer without printing")
        self.edit_button = button("Edit…", lambda: self.edit.emit(name))
        self.remove_button = button("Remove", lambda: self.remove.emit(name))
        row(self.upload_button, self.edit_button, self.remove_button)

    def show_state(
        self, printer: config.Printer, snapshot: fleet.Snapshot | None, bed_marked: bool
    ) -> None:
        self.printer, self.snapshot = printer, snapshot
        state = snapshot.state if snapshot else "not checked"
        self.badge.setText(f"● {_STATE_NAMES.get(state, state)}")
        self.badge.setStyleSheet(
            "color: "
            f"{theme.MODIFIED if state == 'paused' else _STATE_COLOURS.get(state, '#8a8a92')};"
            " font-weight: 700;"
        )
        nozzles = "/".join(f"{n:g}" for n in printer.nozzles)
        model = printer.model or "model not set (gets no queued jobs)"
        self.about.setText(
            f"{model}{f' · {nozzles} mm' if nozzles else ''}\n{printer.kind} · {printer.url}"
        )
        status = snapshot.status if snapshot else None
        active = bool(status and status.state in ("printing", "paused"))
        self.file.setVisible(bool(status and status.filename))
        if status and status.filename:
            text = status.filename
            if active:
                left = status.remaining
                text += f"\n{duration(left)} left" if left is not None else "\ntime left unknown"
            self.file.setText(text)
        self.progress.setVisible(active)
        if active:
            self.progress.setValue(round(status.progress * 100))
        temperatures = status.temperatures if status else ()
        self.temperatures.setVisible(bool(temperatures))
        self.temperatures.setText("   ".join(
            f"{t.name} {t.actual:.0f}/{t.target:.0f}°" for t in temperatures
        ))

        reported = snapshot.filaments if status else ()
        filaments = reported or printer.filaments
        for index, (swatch, text) in enumerate(self.heads):
            held = filaments[index] if index < len(filaments) else None
            # The colour is whatever the printer says: only a real one goes into the style.
            colour = held.colour if held and held.colour else ""
            colour = QColor(colour).name() if QColor.isValidColorName(colour) else "#55555c"
            swatch.setStyleSheet(swatch_style(colour) + " border-radius: 4px;")
            text.setText((held and held.material) or "—")

        if snapshot and snapshot.error:
            self.note.setText(snapshot.error)
        elif snapshot:
            when = time.strftime("%H:%M:%S", time.localtime(snapshot.checked))
            self.note.setText(f"Checked {when}. Filament as reported or entered.")
        else:
            self.note.setText("Not contacted yet. Filament as entered.")
        self.bed_label.setText("Marked clear" if bed_marked else "Not marked clear")
        self.auto.setChecked(printer.auto_start)
        self.auto.setStyleSheet(
            f"color: {theme.MODIFIED}; font-weight: 600;" if printer.auto_start else ""
        )
        self.update_buttons()
        self.fit()

    def fit(self) -> None:
        """Be exactly as tall as the contents: wrapped text otherwise gets squeezed."""
        layout = self.layout()
        layout.invalidate()
        height = layout.totalHeightForWidth(self.width())
        self.setFixedHeight(max(height, layout.totalSizeHint().height()) if height > 0
                            else layout.totalSizeHint().height())
        if hasattr(grid := self.parentWidget(), "relayout"):
            grid.relayout()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.update_buttons()

    def update_buttons(self) -> None:
        state = self.snapshot.state if self.snapshot and self.snapshot.status else None
        free = not self.busy
        self.pause_button.setVisible(state == "printing")
        self.resume_button.setVisible(state == "paused")
        self.cancel_button.setVisible(state in ("printing", "paused"))
        for widget in (self.pause_button, self.resume_button, self.cancel_button,
                       self.refresh_button, self.camera_button, self.bed_button):
            widget.setEnabled(free)
        self.upload_button.setEnabled(free and self.can_upload)
        self.upload_button.setToolTip(
            "Store the sliced plate on the printer without printing" if self.can_upload
            else "Slice a plate in Prepare first, then upload it here."
        )
        self.edit_button.setEnabled(free)
        self.remove_button.setEnabled(free)

    def show_picture(self, data: bytes | None) -> None:
        picture = QPixmap()
        if data and picture.loadFromData(data):
            self.picture.setPixmap(picture.scaledToWidth(
                min(360, picture.width()), Qt.TransformationMode.SmoothTransformation
            ))
        else:
            self.picture.setText("No camera picture from this printer.")
        self.picture.show()
        self.fit()
