"""Printer, filament and process settings, like the left column of Orca."""

from dataclasses import dataclass

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from printbridge import engine, presets
from printbridge.gui import theme
from printbridge.gui.widgets import button, combo, heading, hint, scrolling, swatch_style

DEFAULT_PRINTER = "Snapmaker U1 (0.4 nozzle)"
DEFAULT_PROCESS = "0.20mm Standard"
DEFAULT_FILAMENT = "Generic PLA @U1"
PLATES = ("Textured PEI Plate", "High Temp Plate", "Cool Plate", "Engineering Plate")


@dataclass(frozen=True)
class Field:
    tab: str
    key: str  # process setting
    label: str
    default: str
    choices: tuple[tuple[str, str], ...] = ()  # shown text and value
    percent: bool = False
    flag: bool = False


def _same(*values: str) -> tuple[tuple[str, str], ...]:
    return tuple((value.capitalize(), value) for value in values)


FIELDS = (
    Field("Strength", "wall_loops", "Wall loops", "2"),
    Field("Strength", "top_shell_layers", "Top layers", "5"),
    Field("Strength", "bottom_shell_layers", "Bottom layers", "3"),
    Field("Strength", "sparse_infill_density", "Infill", "15%", percent=True),
    Field("Strength", "sparse_infill_pattern", "Pattern", "grid", _same(
        "grid", "gyroid", "cubic", "adaptivecubic", "crosshatch", "honeycomb", "lightning",
        "line", "rectilinear", "triangles",
    )),
    Field("Support", "enable_support", "Support", "0", flag=True),
    Field("Support", "support_type", "Type", "tree(auto)", (
        ("Tree (auto)", "tree(auto)"), ("Normal (auto)", "normal(auto)"),
    )),
    Field("Others", "brim_type", "Brim", "auto_brim", (
        ("Auto", "auto_brim"), ("Outer only", "outer_only"), ("Inner only", "inner_only"),
        ("Outer and inner", "outer_and_inner"), ("None", "no_brim"),
    )),
    Field("Others", "enable_prime_tower", "Prime tower", "1", flag=True),
)


# Settings without a widget that a warning's fix may change. Nothing else is taken from a
# preset or project file: the engine would accept any setting, including custom G-code.
_EXTRA_LIMITS = {"brim_width": (0.0, 100.0)}


class Sidebar(QWidget):
    changed = Signal()  # any setting that affects the G-code
    printer_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(330)
        self.profiles: engine.Profiles | None = None
        self.colours = list(theme.FILAMENT_COLOURS)
        self._base: dict[str, str] = {}  # the process preset's own values
        self._extra: dict[str, str] = {}  # changed settings that have no widget
        self._loading = False
        self.default_toolhead = 1

        top = QWidget()
        layout = QVBoxLayout(top)
        layout.setContentsMargins(8, 8, 8, 0)
        layout.setSpacing(5)

        self.preset = combo()
        self.preset.setPlaceholderText("Saved presets")
        self.preset.activated.connect(lambda _: self._load_preset())
        row = QHBoxLayout()
        row.addWidget(self.preset, 1)
        row.addWidget(button("Save…", self._save_preset, tip="Save these settings as a preset"))
        self.delete_button = button("Delete", self._delete_preset, tip="Delete the chosen preset")
        row.addWidget(self.delete_button)
        layout.addLayout(row)

        self.printer = combo()
        self.plate = combo(PLATES)
        layout.addWidget(heading("Printer"))
        form = QFormLayout()
        form.addRow("Model", self.printer)
        form.addRow("Plate", self.plate)
        layout.addLayout(form)

        layout.addWidget(heading("Filament"))
        self.swatches: list[QPushButton] = []
        self.filaments: list[QComboBox] = []
        for index in range(len(self.colours)):
            swatch = button(str(index + 1), lambda i=index: self._choose_colour(i))
            swatch.setFixedSize(30, 26)
            swatch.setToolTip(f"Colour of toolhead {index + 1}")
            self.swatches.append(swatch)
            self.filaments.append(combo())
            row = QHBoxLayout()
            row.addWidget(swatch)
            row.addWidget(self.filaments[-1], 1)
            layout.addLayout(row)

        process_page = QWidget()
        column = QVBoxLayout(process_page)
        column.setContentsMargins(0, 6, 0, 0)
        self.process = combo()
        column.addWidget(self.process)
        self.fields: dict[str, QWidget] = {}
        self._labels: dict[str, QLabel] = {}
        groups = QTabWidget()
        groups.setDocumentMode(True)
        forms: dict[str, QFormLayout] = {}
        for spec in FIELDS:
            if spec.tab not in forms:
                page = QWidget()
                forms[spec.tab] = QFormLayout(page)
                groups.addTab(page, spec.tab)
            widget = self._make(spec)
            label = QLabel(spec.label)
            self.fields[spec.key], self._labels[spec.key] = widget, label
            forms[spec.tab].addRow(label, widget)
        column.addWidget(groups)
        self.extra_label = hint()
        column.addWidget(self.extra_label)
        self.reset_button = button("Reset to preset", self.load_process)
        column.addWidget(self.reset_button)
        column.addStretch()

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(scrolling(process_page), "Process")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(top)
        outer.addWidget(self.tabs, 1)

        self.printer.currentTextChanged.connect(lambda _: self._load_printer())
        self.process.currentTextChanged.connect(lambda _: self.load_process())
        for box in (self.plate, *self.filaments):
            box.currentTextChanged.connect(lambda _: self._edited())
        for index in range(len(self.colours)):
            self._paint(index)
        self._refresh_presets()
        self._mark()

    def _make(self, spec: Field) -> QWidget:
        if spec.flag:
            widget = QCheckBox("Enable")
            widget.toggled.connect(lambda _: self._edited())
        elif spec.choices:
            widget = combo()
            for text, value in spec.choices:
                widget.addItem(text, value)
            widget.currentIndexChanged.connect(lambda _: self._edited())
        else:
            widget = QSpinBox(minimum=0, maximum=100 if spec.percent else 50)
            if spec.percent:
                widget.setSuffix(" %")
            widget.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            widget.valueChanged.connect(lambda _: self._edited())
        return widget

    def _get(self, spec: Field) -> str:
        widget = self.fields[spec.key]
        if spec.flag:
            return "1" if widget.isChecked() else "0"
        if spec.choices:
            return str(widget.currentData())
        return f"{widget.value()}%" if spec.percent else str(widget.value())

    def _set(self, spec: Field, value: str) -> None:
        widget = self.fields[spec.key]
        if spec.flag:
            widget.setChecked(value == "1")
        elif spec.choices:
            if widget.findData(value) < 0:
                widget.addItem(value, value)
            widget.setCurrentIndex(widget.findData(value))
        else:
            widget.setValue(round(float(value.rstrip("%"))))

    def _edited(self) -> None:
        if not self._loading:
            self._mark()
            self.changed.emit()

    def _mark(self) -> None:
        """Colour the settings that differ from the preset."""
        overrides = self.overrides()
        for key, label in self._labels.items():
            label.setStyleSheet(f"color: {theme.MODIFIED};" if key in overrides else "")
        extra = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in self._extra.items())
        self.extra_label.setText(f"Also changed: {extra}" if extra else "")
        self.extra_label.setVisible(bool(extra))
        self.reset_button.setVisible(bool(overrides))

    # Profiles

    def set_profiles(self, profiles: engine.Profiles) -> None:
        self.profiles = profiles
        self._fill(self.printer, profiles.names("machine"), DEFAULT_PRINTER)
        self._load_printer()

    @staticmethod
    def _fill(box: QComboBox, names: list[str], prefix: str) -> None:
        box.blockSignals(True)
        box.clear()
        box.addItems(names)
        choice = engine.preferred(names, prefix)
        if choice:
            box.setCurrentText(choice)
        for index, name in enumerate(names):
            box.setItemData(index, name, 3)  # Qt.ItemDataRole.ToolTipRole
        box.setToolTip(box.currentText())
        box.blockSignals(False)

    def _load_printer(self) -> None:
        name = self.printer.currentText()
        if not (self.profiles and name):
            return
        self._loading = True
        self._fill(self.process, self.profiles.names("process", name), DEFAULT_PROCESS)
        filaments = self.profiles.names("filament", name)
        for box in self.filaments:
            self._fill(box, filaments, DEFAULT_FILAMENT)
        self.plate.setCurrentText(self.machine().get("default_bed_type", PLATES[0]))
        self.load_process()
        self._loading = False
        self.printer_changed.emit()
        self.changed.emit()

    def load_process(self) -> None:
        """Show the preset's own values, so changes are made relative to it."""
        name = self.process.currentText()
        if not (self.profiles and name):
            return
        settings = self.profiles.resolve("process", name)
        was_loading, self._loading = self._loading, True
        self._extra = {}
        for spec in FIELDS:
            self._set(spec, str(settings.get(spec.key, spec.default)))
        # Read back, so that "1" and "1%" style differences do not count as changes.
        self._base = {spec.key: self._get(spec) for spec in FIELDS}
        self._loading = was_loading
        self._edited()

    def machine(self) -> dict:
        return self.profiles.resolve("machine", self.printer.currentText())

    def overrides(self) -> dict[str, str]:
        changed = {
            spec.key: value
            for spec in FIELDS
            if (value := self._get(spec)) != self._base.get(spec.key, value)
        }
        return self._extra | changed

    def apply(self, changes: dict[str, str]) -> list[str]:
        """Change process settings, as a warning's one-click fix does.

        Returns the settings that were refused as unknown or invalid.
        """
        specs = {spec.key: spec for spec in FIELDS}
        refused = []
        self._loading = True
        try:
            for key, value in changes.items():
                try:
                    if key in specs:
                        self._set(specs[key], value)
                    else:
                        low, high = _EXTRA_LIMITS[key]
                        if not low <= float(value) <= high:
                            raise ValueError(key)
                        self._extra[key] = value
                except (KeyError, ValueError, OverflowError):
                    refused.append(key)
        finally:
            self._loading = False
        self._edited()
        return refused

    def resolved_process(self) -> dict:
        return self.profiles.resolve("process", self.process.currentText()) | self.overrides()

    def resolved_filament(self, toolhead: int) -> dict:
        return self.profiles.resolve("filament", self.filaments[toolhead - 1].currentText())

    def ready(self) -> bool:
        boxes = (self.printer, self.process, *self.filaments)
        return self.profiles is not None and all(box.currentText() for box in boxes)

    # Colours

    def _choose_colour(self, index: int) -> None:
        colour = QColorDialog.getColor(QColor(self.colours[index]), self)
        if colour.isValid():
            self.colours[index] = colour.name()
            self._paint(index)
            self._edited()

    def _paint(self, index: int) -> None:
        self.swatches[index].setStyleSheet(swatch_style(self.colours[index]))

    # Presets

    def current(self) -> presets.Preset:
        return presets.Preset(
            printer=self.printer.currentText(),
            process=self.process.currentText(),
            plate=self.plate.currentText(),
            filaments=tuple(box.currentText() for box in self.filaments),
            colours=tuple(self.colours),
            toolhead=self.default_toolhead,
            overrides=self.overrides(),
        )

    def restore(self, preset: presets.Preset) -> list[str]:
        """Show saved settings. Returns the profile names that are no longer available."""
        missing: list[str] = []

        def choose(box: QComboBox, name: str) -> None:
            if box.findText(name) < 0:
                missing.append(name)
            else:
                box.setCurrentText(name)
                box.setToolTip(name)

        choose(self.printer, preset.printer)
        self._loading = True
        choose(self.process, preset.process)
        self.load_process()
        choose(self.plate, preset.plate)
        for box, name in zip(self.filaments, preset.filaments, strict=False):
            choose(box, name)
        for index, colour in enumerate(preset.colours[: len(self.colours)]):
            if QColor(colour).isValid():
                self.colours[index] = QColor(colour).name()
                self._paint(index)
        self.default_toolhead = min(preset.toolhead, len(self.colours))
        self._loading = False
        return missing + self.apply(dict(preset.overrides))

    def _refresh_presets(self, chosen: str = "") -> None:
        self.preset.clear()
        self.preset.addItems(sorted(presets.load_presets()))
        self.preset.setCurrentIndex(self.preset.findText(chosen))
        self.delete_button.setEnabled(bool(chosen))

    def _load_preset(self) -> None:
        name = self.preset.currentText()
        preset = presets.load_presets().get(name)
        if preset and self.profiles:
            missing = self.restore(preset)
            self.delete_button.setEnabled(True)
            if missing:
                QMessageBox.warning(
                    self, "Preset", "Not available here, so left unchanged:\n" + "\n".join(missing)
                )

    def _save_preset(self) -> None:
        name, accepted = QInputDialog.getText(
            self, "Save preset", "Preset name:", text=self.preset.currentText()
        )
        name = name.strip()
        if not (accepted and name):
            return
        if name in presets.load_presets():
            answer = QMessageBox.question(self, "Save preset", f"Replace the preset “{name}”?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            presets.save_preset(name, self.current())
        except OSError as error:
            QMessageBox.warning(self, "Save preset", str(error))
        else:
            self._refresh_presets(name)

    def _delete_preset(self) -> None:
        name = self.preset.currentText()
        answer = QMessageBox.question(self, "Delete preset", f"Delete the preset “{name}”?")
        if name and answer == QMessageBox.StandardButton.Yes:
            try:
                presets.delete_preset(name)
            except OSError as error:
                QMessageBox.warning(self, "Delete preset", str(error))
            self._refresh_presets()
