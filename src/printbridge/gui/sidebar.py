"""Printer, filament and process settings, like the left column of Orca."""

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from printbridge import engine
from printbridge.gui import theme

DEFAULT_PRINTER = "Snapmaker U1 (0.4 nozzle)"
DEFAULT_PROCESS = "0.20mm Standard"
DEFAULT_FILAMENT = "Generic PLA @U1"
PLATES = ("Textured PEI Plate", "High Temp Plate", "Cool Plate", "Engineering Plate")
BRIMS = {"Auto": "auto_brim", "Outer only": "outer_only", "None": "no_brim"}


def combo() -> QComboBox:
    box = QComboBox()
    # Long profile names must not widen the sidebar.
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(12)
    return box


def fill(box: QComboBox, names: list[str], prefix: str) -> None:
    box.blockSignals(True)
    box.clear()
    box.addItems(names)
    choice = engine.preferred(names, prefix)
    if choice:
        box.setCurrentText(choice)
    box.blockSignals(False)


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("section")
    return label


class Sidebar(QWidget):
    changed = Signal()  # any setting that affects the G-code
    printer_changed = Signal()
    look_changed = Signal()  # colour of the model on the plate

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(340)
        self.profiles: engine.Profiles | None = None
        layout = QVBoxLayout(self)

        self.printer = combo()
        self.plate = combo()
        self.plate.addItems(PLATES)
        layout.addWidget(heading("Printer"))
        printer_form = QFormLayout()
        printer_form.addRow("Model", self.printer)
        printer_form.addRow("Plate", self.plate)
        layout.addLayout(printer_form)

        layout.addWidget(heading("Filament"))
        self.colours = list(theme.FILAMENT_COLOURS)
        self.swatches: list[QPushButton] = []
        self.filaments: list[QComboBox] = []
        for index in range(len(self.colours)):
            swatch = QPushButton(str(index + 1))
            swatch.setFixedSize(30, 28)
            swatch.setToolTip(f"Colour of toolhead {index + 1}")
            swatch.clicked.connect(lambda _=False, i=index: self.choose_colour(i))
            self.swatches.append(swatch)
            self.filaments.append(combo())
            row = QHBoxLayout()
            row.addWidget(swatch)
            row.addWidget(self.filaments[-1], 1)
            layout.addLayout(row)
            self.paint_swatch(index)

        layout.addWidget(heading("Process"))
        self.process = combo()
        self.toolhead = combo()
        self.toolhead.addItems([f"Toolhead {n}" for n in range(1, 5)])
        self.walls = QSpinBox(minimum=1, maximum=20)
        self.infill = QSpinBox(minimum=0, maximum=100, suffix=" %")
        self.support = QCheckBox("Enable")
        self.brim = combo()
        self.brim.addItems(BRIMS)
        form = QFormLayout()
        form.addRow("Preset", self.process)
        form.addRow("Print with", self.toolhead)
        form.addRow("Wall loops", self.walls)
        form.addRow("Infill", self.infill)
        form.addRow("Support", self.support)
        form.addRow("Brim", self.brim)
        layout.addLayout(form)
        layout.addStretch()

        self.printer.currentTextChanged.connect(self.load_printer)
        self.process.currentTextChanged.connect(self.load_process)
        self.toolhead.currentIndexChanged.connect(lambda _: self.look_changed.emit())
        for box in (self.plate, self.process, self.toolhead, self.brim, *self.filaments):
            box.currentTextChanged.connect(lambda _: self.changed.emit())
        for spin in (self.walls, self.infill):
            spin.valueChanged.connect(lambda _: self.changed.emit())
        self.support.toggled.connect(lambda _: self.changed.emit())

    def set_profiles(self, profiles: engine.Profiles) -> None:
        self.profiles = profiles
        fill(self.printer, profiles.names("machine"), DEFAULT_PRINTER)
        self.load_printer()

    def load_printer(self) -> None:
        name = self.printer.currentText()
        if not (self.profiles and name):
            return
        fill(self.process, self.profiles.names("process", name), DEFAULT_PROCESS)
        filaments = self.profiles.names("filament", name)
        for box in self.filaments:
            fill(box, filaments, DEFAULT_FILAMENT)
        self.plate.setCurrentText(self.machine().get("default_bed_type", PLATES[0]))
        self.load_process()
        self.printer_changed.emit()
        self.changed.emit()

    def load_process(self) -> None:
        """Show the preset's own values, so changes are made relative to it."""
        name = self.process.currentText()
        if not (self.profiles and name):
            return
        settings = self.profiles.resolve("process", name)
        self.walls.setValue(int(settings.get("wall_loops", 2)))
        self.infill.setValue(round(float(settings.get("sparse_infill_density", "15%").rstrip("%"))))
        self.support.setChecked(settings.get("enable_support") == "1")
        brim = settings.get("brim_type", "auto_brim")
        self.brim.setCurrentText(next((k for k, v in BRIMS.items() if v == brim), "Auto"))

    def machine(self) -> dict:
        return self.profiles.resolve("machine", self.printer.currentText())

    def choose_colour(self, index: int) -> None:
        colour = QColorDialog.getColor(QColor(self.colours[index]), self)
        if colour.isValid():
            self.colours[index] = colour.name()
            self.paint_swatch(index)
            self.look_changed.emit()
            self.changed.emit()

    def paint_swatch(self, index: int) -> None:
        colour = self.colours[index]
        ink = "black" if QColor(colour).lightness() > 130 else "white"
        self.swatches[index].setStyleSheet(
            f"background: {colour}; color: {ink}; font-weight: 600; padding: 0;"
        )

    def model_colour(self) -> str:
        return self.colours[self.toolhead.currentIndex()]

    def ready(self) -> bool:
        boxes = (self.printer, self.process, *self.filaments)
        return all(box.currentText() for box in boxes)

    def job(self, model: Path) -> engine.Job:
        return engine.Job(
            model=model,
            machine=self.printer.currentText(),
            process=self.process.currentText(),
            filaments=tuple(box.currentText() for box in self.filaments),
            colours=tuple(self.colours),
            toolhead=self.toolhead.currentIndex() + 1,
            plate=self.plate.currentText(),
            overrides={
                "wall_loops": str(self.walls.value()),
                "sparse_infill_density": f"{self.infill.value()}%",
                "enable_support": "1" if self.support.isChecked() else "0",
                "brim_type": BRIMS[self.brim.currentText()],
            },
        )
