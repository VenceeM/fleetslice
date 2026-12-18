"""What makes the window easier for a newcomer: reasons, progress, recent files, looks."""

import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QLabel, QMessageBox, QProgressBar

from fleetslice.gui import recent, theme
from fleetslice.gui.jobs import PREPARE
from fleetslice.gui.welcome import WelcomeDialog
from fleetslice.gui.widgets import button, clear_layout

NARROW = 1500  # pixels; below this the side panels give room to the plate

GETTING_STARTED = (
    "1. Add a model: drag an STL, OBJ or 3MF file into the window, or press “+ Add”.\n\n"
    "2. Check the printer and filament on the left. They must match what is in the machine.\n\n"
    "3. Press “Slice plate”. Warnings under the plate say what may go wrong and how to fix it.\n\n"
    "4. Look through the layers in Preview.\n\n"
    "5. Press “Export G-code” to save the file, or add your printer in Device and upload it "
    "there. Uploading never starts a print."
)


class Comfort:
    """Mixed into the main window."""

    def _progress_widgets(self, status) -> None:
        self.details = ""
        self.details_button = button("Details…", self.show_error_details,
                                     tip="The slicing program's own words")
        self.details_button.hide()
        status.addWidget(self.details_button)
        self.progress_label = QLabel()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # the engine does not report how far it is
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(140, 10)
        self.cancel_slice = button("Cancel", self.slice_or_cancel, tip="Stop slicing")
        for widget in (self.progress_label, self.progress, self.cancel_slice):
            widget.hide()
            status.addWidget(widget)
        self.why = QLabel(objectName="hint")
        status.addWidget(self.why)
        self._slice_started = 0.0
        self.ticker = QTimer(self, interval=500)
        self.ticker.timeout.connect(self._tick)

    def _tick(self) -> None:
        seconds = int(time.monotonic() - self._slice_started)
        self.progress_label.setText(f"Slicing… {seconds} s")

    def show_details(self, text: str) -> None:
        self.details = text
        self.details_button.show()

    def show_error_details(self) -> None:
        QMessageBox.information(self, "Details", self.details)

    # Why something is greyed out

    def slice_blocker(self) -> str:
        """Why the plate cannot be sliced, and what to do; empty if it can."""
        if self.executable is None:
            return "Choose the slicing program first (Help ▸ Setup)."
        if not self.sidebar.ready():
            return "Choose a printer, filament and quality preset on the left."
        if not self.document.plate.objects:
            return "Add a model first."
        if problems := self.document.plate.problems():
            return f"{str(problems[0]).rstrip('.')}. Press Arrange, or move or scale it."
        return ""

    def explain_actions(self) -> None:
        busy = self.slicer.busy
        if busy and not self.ticker.isActive():
            self._slice_started = time.monotonic()
            self.ticker.start()
            self._tick()
            self.details_button.hide()
        elif not busy:
            self.ticker.stop()
        for widget in (self.progress_label, self.progress, self.cancel_slice):
            widget.setVisible(busy)

        blocker = "" if busy else self.slice_blocker()
        self.why.setText(f"To slice: {blocker}" if blocker else "")
        self.why.setVisible(bool(blocker) and bool(self.document.plate.objects))
        self.slice_button.setToolTip(
            "Stop slicing" if busy else blocker or "Turn the plate into a print file (Ctrl+R)"
        )
        unsliced = "" if self.result else "Slice the plate first."
        self.export_button.setToolTip(unsliced or "Save the print file (Ctrl+E)")
        # Once sliced, saving is the next step.
        name = "primary" if self.result else ""
        if self.export_button.objectName() != name:
            self.export_button.setObjectName(name)
            self.export_button.style().unpolish(self.export_button)
            self.export_button.style().polish(self.export_button)
        self.tabs.button(1).setToolTip(unsliced or "Look through the layers (Ctrl+2)")

        for widget, action, tip in self._tools:
            why = "" if action.isEnabled() else self._why_disabled(action)
            widget.setToolTip(f"{tip}\n{why}" if why else tip)

    def _why_disabled(self, action) -> str:
        if self.slicer.busy:
            return "Wait for slicing to finish, or cancel it."
        if action is self.undo_action:
            return "Nothing to undo."
        if action is self.redo_action:
            return "Nothing to redo."
        if action is self.export_action:
            return "Slice the plate first."
        if self.working and action in (self.repair_action, self.orient_action):
            return f"{self.working}…"
        if not self.document.plate.objects:
            return "Add a model first."
        if action is self.paint_action and self.document.plate.bed.toolheads == 1:
            return "This printer prints with one filament."
        return "Click a model to select it first."

    # Recent files

    def recent_changed(self) -> None:
        paths = recent.load(self.settings)
        self.recent_menu.clear()
        for path in paths:
            action = self.recent_menu.addAction(path.name.replace("&", "&&"))
            action.setToolTip(str(path))
            action.triggered.connect(lambda _=False, p=path: self.open_paths([p]))
        self.recent_menu.setEnabled(bool(paths))
        clear_layout(self.empty_recent)
        if paths:
            self.empty_recent.addWidget(QLabel("Recent:", objectName="hint"))
        for path in paths[:3]:
            link = button(path.name.replace("&", "&&"),
                          lambda p=path: self.open_paths([p]), "flat", str(path))
            self.empty_recent.addWidget(link)
        self._place_empty()

    # Looks

    def set_auto_prepare(self, on: bool) -> None:
        self.settings.setValue("auto_prepare", on)
        self.auto_action.setChecked(on)

    def set_simple(self, simple: bool) -> None:
        self.settings.setValue("simple", simple)
        self.simple_action.setChecked(simple)
        self.sidebar.set_simple(simple)

    def set_theme(self, name: str) -> None:
        name = theme.apply(name)
        self.settings.setValue("theme", name)
        self.light_action.setChecked(name == "light")
        self._dress()
        self.view.setBackgroundColor(theme.VIEW)
        self.view.set_bed(self.view.bed)
        self.sidebar._mark()
        self.sidebar.panel._show()
        self.refresh_scene()

    def _dress(self) -> None:
        colours = theme.THEMES[str(self.settings.value("theme", "dark"))]
        # The style sheet leaves arrows and shading to the palette, which must match it.
        self.setPalette(QPalette(QColor(colours["button"]), QColor(colours["window"])))
        self.setStyleSheet(theme.STYLE)

    def fit_to_width(self) -> None:
        narrow = self.width() < NARROW
        self.sidebar.setFixedWidth(350 if narrow else 400)
        self.preview.setFixedWidth(250 if narrow else 280)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_to_width()

    # Help

    def show_setup(self) -> None:
        if self.slicer.busy:
            return
        dialog = WelcomeDialog(self)
        dialog.exec()
        dialog.deleteLater()
        self.show_tab(PREPARE)

    def first_run(self) -> None:
        if not self.settings.value("setup_done") and not self.had_saved_settings:
            self.show_setup()

    def show_getting_started(self) -> None:
        QMessageBox.information(self, "Getting started", GETTING_STARTED)
