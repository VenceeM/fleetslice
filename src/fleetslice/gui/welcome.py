"""First-run setup: the printer, its filament, the slicing program and how much to show."""

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QVBoxLayout

from fleetslice import engine
from fleetslice.gui.widgets import button, combo, hint

# The printers most people have, offered before the long list.
_COMMON = (
    "Snapmaker U1 (0.4 nozzle)", "Bambu Lab A1 mini 0.4 nozzle", "Bambu Lab P1S 0.4 nozzle",
    "Bambu Lab P2S 0.4 nozzle",
)


class WelcomeDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window_ = window
        self.first = not window.settings.value("setup_done") and not window.had_saved_settings
        self.setWindowTitle("Set up Fleetslice")
        self.setMinimumWidth(480)
        column = QVBoxLayout(self)
        column.addWidget(hint(
            "Tell Fleetslice what you print with. You can change all of this later. "
            "No printer is searched for or contacted."
        ))
        form = QFormLayout()
        column.addLayout(form)
        self.printer = combo()
        form.addRow("Printer", self.printer)
        self.filament = combo()
        form.addRow("Filament", self.filament)
        self.engines = hint()
        form.addRow("Slicing program", self.engines)
        self.locate = button("Locate Orca…", self._locate,
                             tip="Choose the Snapmaker Orca or OrcaSlicer program file")
        form.addRow("", self.locate)
        self.simple = QCheckBox("Simple mode: show only the common settings")
        self.simple.setChecked(self.first or window.sidebar.panel.simple)
        column.addWidget(self.simple)
        self.light = QCheckBox("Light theme")
        self.light.setChecked(window.light_action.isChecked())
        column.addWidget(self.light)
        buttons = QDialogButtonBox()
        buttons.addButton("Done", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Skip", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)
        self.printer.currentTextChanged.connect(lambda _: self._filaments())
        self._printers()

    def _printers(self) -> None:
        box = self.window_.sidebar.printer
        names = [box.itemText(i) for i in range(box.count())]
        common = [name for name in _COMMON if name in names]
        self.printer.blockSignals(True)
        self.printer.clear()
        self.printer.addItems(common)
        if common:
            self.printer.insertSeparator(len(common))
        self.printer.addItems([name for name in names if name not in common])
        self.printer.setCurrentText(box.currentText())
        self.printer.blockSignals(False)
        found = []
        if any(name.startswith("Snapmaker") for name in names):
            found.append("Snapmaker printers: ready")
        else:
            found.append("Snapmaker printers: Snapmaker Orca not found")
        if any(name.startswith("Bambu") for name in names):
            found.append("Bambu Lab printers: ready")
        else:
            found.append("Bambu Lab printers: OrcaSlicer 2.4.2 not found")
        self.engines.setText("\n".join(found))
        self._filaments()

    def _filaments(self) -> None:
        sidebar = self.window_.sidebar
        name = self.printer.currentText()
        self.filament.clear()
        if not name:
            return
        profiles = sidebar.profiles
        if sidebar._engines:
            profiles = engine.engine_for(sidebar._engines, name).profiles
        names = profiles.names("filament", name)
        self.filament.addItems(names)
        current = sidebar.filaments[0].currentText()
        if name == sidebar.printer.currentText() and current in names:
            self.filament.setCurrentText(current)
        elif generic := next((n for n in names if n.startswith("Generic PLA")), None):
            self.filament.setCurrentText(generic)

    def _locate(self) -> None:
        self.window_.choose_engine()
        self._printers()

    def accept(self) -> None:
        window, sidebar = self.window_, self.window_.sidebar
        name, filament = self.printer.currentText(), self.filament.currentText()
        if name and name != sidebar.printer.currentText():
            sidebar.printer.setCurrentText(name)
        if filament and filament != sidebar.filaments[0].currentText():
            for box in sidebar.filaments:
                box.setCurrentText(filament)
        window.set_simple(self.simple.isChecked())
        if self.light.isChecked() != window.light_action.isChecked():
            window.set_theme("light" if self.light.isChecked() else "dark")
        window.settings.setValue("setup_done", True)
        super().accept()

    def reject(self) -> None:
        self.window_.settings.setValue("setup_done", True)
        super().reject()
