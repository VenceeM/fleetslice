"""Printer, filament and process settings, like the left column of Orca."""

from collections.abc import Callable, Sequence

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fleetslice import checks, engine, presets, schema
from fleetslice.gui import theme
from fleetslice.gui.dialogs import FilamentDialog
from fleetslice.gui.settings_panel import SettingsPanel
from fleetslice.gui.widgets import button, combo, heading, hint, swatch_style

DEFAULT_PRINTER = "Snapmaker U1 (0.4 nozzle)"
DEFAULT_PROCESS = "0.20mm Standard"
DEFAULT_FILAMENT = "Generic PLA @U1"
PLATES = ("Textured PEI Plate", "High Temp Plate", "Cool Plate", "Engineering Plate")


# What engine.Support chooses from the materials once an interface toolhead is picked.
_FROM_MATERIALS = (
    "support_top_z_distance", "support_bottom_z_distance", "support_interface_spacing",
    "support_interface_pattern", "independent_support_layer_height",
)
_SUPPORT_HEADS = ("support_filament", "support_interface_filament")


class Sidebar(QWidget):
    changed = Signal()  # any setting that affects the G-code
    printer_changed = Signal()
    notice = Signal(str)  # something the user should be told

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(400)
        self.profiles: engine.Profiles | None = None  # of the chosen printer's engine
        self.executable = None  # the program that slices for it
        self._engines: list[engine.Engine] = []
        self.colours = list(theme.FILAMENT_COLOURS)
        self.toolheads = len(self.colours)  # filaments the chosen printer prints with
        self.filament_overrides: list[dict[str, str]] = [{} for _ in self.colours]
        self._hidden: dict[str, str] = {}  # changed settings that have no widget
        self._loading = False
        self.default_toolhead = 1
        # Set by the window: the toolheads the objects print with.
        self.model_heads: Callable[[], Sequence[int]] = lambda: (1,)

        top = QWidget()
        layout = QVBoxLayout(top)
        layout.setContentsMargins(8, 8, 8, 0)
        layout.setSpacing(5)

        self.preset = combo()
        self.preset.setPlaceholderText("Saved presets")
        self.preset.activated.connect(lambda _: self._load_preset())
        self.preset.setToolTip("Settings you saved earlier")
        self.preset_row = QWidget()
        row = QHBoxLayout(self.preset_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.preset, 1)
        row.addWidget(button("Save…", self._save_preset, tip="Save these settings as a preset"))
        self.delete_button = button("Delete", self._delete_preset, tip="Delete the chosen preset")
        row.addWidget(self.delete_button)
        layout.addWidget(self.preset_row)

        self.printer = combo()
        self.plate = combo(PLATES)
        layout.addWidget(heading("Printer"))
        form = QFormLayout()
        form.addRow("Model", self.printer)
        form.addRow("Plate", self.plate)
        form.labelForField(self.printer).setToolTip("The printer you are slicing for")
        self.plate.setToolTip("The build plate that is on the printer now")
        layout.addLayout(form)

        layout.addWidget(heading("Filament"))
        self.swatches: list[QPushButton] = []
        self.tune: list[QPushButton] = []
        self.filaments: list[QComboBox] = []
        for index in range(len(self.colours)):
            swatch = button(str(index + 1), lambda i=index: self._choose_colour(i))
            swatch.setFixedSize(30, 26)
            swatch.setToolTip(f"Colour of toolhead {index + 1}")
            self.swatches.append(swatch)
            self.filaments.append(combo())
            self.filaments[-1].setToolTip(f"The filament loaded in toolhead {index + 1}")
            row = QHBoxLayout()
            row.addWidget(swatch)
            row.addWidget(self.filaments[-1], 1)
            tune = button("⚙", lambda i=index: self.tune_filament(i))
            tune.setFixedWidth(34)
            self.tune.append(tune)
            row.addWidget(tune)
            layout.addLayout(row)

        process_page = QWidget()
        column = QVBoxLayout(process_page)
        column.setContentsMargins(6, 6, 2, 4)
        self.process = combo()
        self.process.setToolTip("Quality preset: a smaller layer height is finer and slower")
        column.addWidget(self.process)
        self.panel = SettingsPanel(schema.PROCESS, schema.TABS)
        # Left alone these follow the materials, so choosing the preset's number is a choice.
        self.panel.pinned = set(_FROM_MATERIALS)
        self.fields: dict[str, QWidget] = {
            key: row.editor for key, row in self.panel.rows.items()
        }
        self.panel.changed.connect(self._edited)
        for key in _SUPPORT_HEADS:
            self.fields[key].activated.connect(lambda _: self._support_toolhead_chosen())
        column.addWidget(self.panel, 1)
        self.support_note = hint()
        column.addWidget(self.support_note)
        self.extra_label = hint()
        column.addWidget(self.extra_label)
        self.reset_button = button("Reset all to preset", self.load_process)
        column.addWidget(self.reset_button)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(process_page, "Process")

        self.simple_note = hint("Simple mode shows the settings most people change. Turn it "
                                "off in the View menu (Ctrl+M) to see them all.")
        self.simple_note.hide()
        column.addWidget(self.simple_note)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(top)
        outer.addWidget(self.tabs, 1)

        self.printer.currentTextChanged.connect(lambda _: self._load_printer())
        self.process.currentTextChanged.connect(lambda _: self.load_process())
        self.plate.currentTextChanged.connect(lambda _: self._edited())
        for index, box in enumerate(self.filaments):
            box.currentTextChanged.connect(lambda _, i=index: self._filament_changed(i))
        for index in range(len(self.colours)):
            self._paint(index)
        self._refresh_presets()
        self._mark()

    def set_simple(self, simple: bool) -> None:
        self.panel.set_simple(simple)
        self.preset_row.setVisible(not simple)
        self.simple_note.setVisible(simple)

    def _support_toolhead_chosen(self) -> None:
        """Settings restored for other toolheads must not survive a new choice."""
        for key in _FROM_MATERIALS:
            self._hidden.pop(key, None)
        self.panel.forget(*(k for k in _FROM_MATERIALS if k in self.panel.settings))
        self._edited()

    def _edited(self) -> None:
        if not self._loading:
            self._mark()
            self.changed.emit()

    def _mark(self) -> None:
        extra = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in self._hidden.items())
        self.extra_label.setText(f"Also changed: {extra}" if extra else "")
        self.extra_label.setVisible(bool(extra))
        self.reset_button.setVisible(bool(self.overrides()))
        for index, tune in enumerate(self.tune):
            changes = self.filament_overrides[index]
            tune.setStyleSheet(f"color: {theme.MODIFIED}; font-weight: 700;" if changes else "")
            names = ", ".join(
                f"{schema.FILAMENT_BY_KEY[k].label.lower()} {v}" for k, v in changes.items()
            )
            tune.setToolTip(f"Filament settings of toolhead {index + 1}"
                            + (f". Changed: {names}" if names else ""))
        self.update_support_note()

    # Filament

    def _filament_changed(self, index: int) -> None:
        # Temperatures tuned for one filament must not carry over to another.
        if self.filament_overrides[index]:
            self.filament_overrides[index] = {}
            self._mark()
            self.notice.emit(f"Toolhead {index + 1}: the filament settings you changed were "
                             "cleared with the filament.")
        self._edited()

    def tune_filament(self, index: int) -> None:
        if not (self.profiles and self.filaments[index].currentText()):
            return
        name = self.filaments[index].currentText()
        profile = self.profiles.resolve("filament", name)
        dialog = FilamentDialog(
            f"Toolhead {index + 1}: {name}", profile, self.plate.currentText(),
            self.filament_overrides[index], self,
        )
        if dialog.exec():
            self.set_filament(index, dialog.values())

    def set_filament(self, index: int, values: dict[str, str]) -> list[str]:
        """Keep a toolhead's filament changes. Returns those refused as out of range."""
        profile = self.profiles.resolve("filament", self.filaments[index].currentText())
        kept, refused = {}, []
        for key, value in values.items():
            try:
                schema.with_filament_overrides(profile, {key: value}, None)
            except ValueError:
                refused.append(key)
            else:
                kept[key] = value
        self.filament_overrides[index] = kept
        self._edited()
        return refused

    def _support(self) -> tuple[dict[str, str], str]:
        """Settings that follow from the support toolheads, and what to tell the user."""
        if not self.ready() or self.toolheads == 1:
            return {}, ""
        if not self.fields["enable_support"].isChecked():
            return {}, ""
        try:
            body = int(self.fields["support_filament"].currentData())
            interface = int(self.fields["support_interface_filament"].currentData())
            if not interface:
                return {}, ""
            types = [
                str((self.resolved_filament(n).get("filament_type") or [""])[0])
                for n in range(1, len(self.filaments) + 1)
            ]
            heads = list(self.model_heads())
            settings = engine.Support(
                body_toolhead=body, interface_toolhead=interface
            ).overrides(types, heads)
        except (ValueError, IndexError, engine.EngineError):
            return {}, ""
        for key in ("enable_support", "support_type", "support_threshold_angle"):
            del settings[key]  # these have their own fields
        model = "/".join(sorted({types[head - 1] for head in heads}))
        if settings["support_top_z_distance"] == "0":
            note = (f"Interface in {types[interface - 1]} under {model}: different materials, "
                    "so it touches the model and is solid.")
        else:
            note = (f"Interface in {types[interface - 1]}, which the model uses too, so a "
                    "0.2 mm gap is left to get it off.")
        return settings, note

    def update_support_note(self) -> None:
        note = self._support()[1]
        if note and self.overrides().keys() & set(_FROM_MATERIALS):
            note += " Your own gap and interface settings are used instead."
        self.support_note.setText(note)
        self.support_note.setVisible(bool(note))

    def slicing_overrides(self) -> dict[str, str]:
        """The changed settings plus what follows from them; what a slice is made with.

        Presets and projects keep only overrides(), so the rest follows the materials.
        """
        chosen, follows = self.overrides(), self._support()[0]
        kept = {k: v for k, v in chosen.items() if k in _FROM_MATERIALS}
        return chosen | follows | kept

    # Profiles

    def set_profiles(self, profiles: engine.Profiles) -> None:
        self._engines = []
        self.profiles = profiles
        self._fill(self.printer, profiles.names("machine"), DEFAULT_PRINTER)
        self._load_printer()

    def set_engines(self, engines: list[engine.Engine]) -> None:
        """Offer the printers of every installed slicing engine."""
        self._engines = list(engines)
        names = sorted({n for found in engines for n in found.profiles.names("machine")})
        self._fill(self.printer, names, DEFAULT_PRINTER)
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
        if self._engines and name:
            found = engine.engine_for(self._engines, name)
            self.profiles, self.executable = found.profiles, found.executable
        if not (self.profiles and name):
            return
        self._loading = True
        self.filament_overrides = [{} for _ in self.colours]
        machine = self.machine()
        bambu = engine.is_bambu(machine)
        process, filament = DEFAULT_PROCESS, DEFAULT_FILAMENT
        if bambu:
            process = machine.get("default_print_profile", process)
            filament = (machine.get("default_filament_profile") or [filament])[0]
        self._fill(self.process, self.profiles.names("process", name), process)
        filaments = self.profiles.names("filament", name)
        for box in self.filaments:
            self._fill(box, filaments, filament)
        self._show_toolheads(engine.toolheads_of(machine))
        self.plate.blockSignals(True)
        self.plate.clear()
        self.plate.addItems(engine.plates_for(self.profiles, machine))
        self.plate.blockSignals(False)
        self.plate.setCurrentText(engine.default_plate(self.profiles, machine) or PLATES[0])
        self.load_process()
        self.panel.set_limits(lambda setting: schema.machine_limits(setting, machine))
        self._loading = False
        self._mark()
        self.printer_changed.emit()
        self.changed.emit()

    def _show_toolheads(self, count: int) -> None:
        self.toolheads = count
        for index, widgets in enumerate(
            zip(self.swatches, self.filaments, self.tune, strict=True)
        ):
            for widget in widgets:
                widget.setVisible(index < count)
        self.swatches[0].setToolTip("Colour of the filament" if count == 1
                                    else "Colour of toolhead 1")
        self.panel.set_unused(schema.MULTI_TOOLHEAD if count == 1 else frozenset())
        self.default_toolhead = min(self.default_toolhead, count)

    def load_process(self) -> None:
        """Show the preset's own values, so changes are made relative to it."""
        name = self.process.currentText()
        if not (self.profiles and name):
            return
        settings = self.profiles.resolve("process", name)
        self._hidden = {}
        self.panel.load(settings)
        self._edited()

    def machine(self) -> dict:
        return self.profiles.resolve("machine", self.printer.currentText())

    def overrides(self) -> dict[str, str]:
        chosen = self._hidden | self.panel.overrides()
        if self.toolheads == 1:
            chosen = {k: v for k, v in chosen.items() if k not in schema.MULTI_TOOLHEAD}
        return chosen

    def apply(self, changes: dict[str, str]) -> list[str]:
        """Change process settings, as a warning's one-click fix does.

        Returns the settings that were refused as unknown or invalid.
        """
        refused = []
        for key, value in changes.items():
            if key in self.panel.settings:
                if not self.panel.set(key, value):
                    refused.append(key)
            elif schema.valid(key, value):
                self._hidden[key] = value
            else:
                refused.append(key)
        self._edited()
        return refused

    def resolved_process(self) -> dict:
        preset = self.profiles.resolve("process", self.process.currentText())
        return preset | self.slicing_overrides()

    def resolved_filament(self, toolhead: int) -> dict:
        profile = self.profiles.resolve("filament", self.filaments[toolhead - 1].currentText())
        plate = checks.PLATE_TEMPERATURES.get(self.plate.currentText())
        try:
            return schema.with_filament_overrides(
                profile, self.filament_overrides[toolhead - 1], plate
            )
        except ValueError:
            return profile  # refused, with the reason, when slicing

    def ready(self) -> bool:
        boxes = (self.printer, self.process, *self.filaments[: self.toolheads])
        return self.profiles is not None and all(box.currentText() for box in boxes)

    # Colours

    def _choose_colour(self, index: int) -> None:
        colour = QColorDialog.getColor(QColor(self.colours[index]), self)
        if colour.isValid():
            self.colours[index] = colour.name()
            self._paint(index)
            self._edited()

    def set_colour(self, index: int, colour: str) -> None:
        self.colours[index] = QColor(colour).name()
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
            filaments=tuple(box.currentText() for box in self.filaments[: self.toolheads]),
            colours=tuple(self.colours[: self.toolheads]),
            toolhead=self.default_toolhead,
            overrides=self.overrides(),
            filament_overrides=(
                tuple(dict(v) for v in self.filament_overrides[: self.toolheads])
                if any(self.filament_overrides) else ()
            ),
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
        for box, name in zip(self.filaments[: self.toolheads], preset.filaments, strict=False):
            choose(box, name)
        for index, colour in enumerate(preset.colours[: len(self.colours)]):
            if QColor(colour).isValid():
                self.colours[index] = QColor(colour).name()
                self._paint(index)
        self.default_toolhead = min(preset.toolhead, self.toolheads)
        self._loading = False
        for index in range(len(self.filaments)):
            saved = preset.filament_overrides[index : index + 1]
            if self.profiles and self.filaments[index].currentText():
                refused = self.set_filament(index, dict(saved[0]) if saved else {})
                missing += [f"toolhead {index + 1} {key}" for key in refused]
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
