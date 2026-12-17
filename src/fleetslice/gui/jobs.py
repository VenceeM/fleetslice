"""Starting slices, keeping their results, and the calibration job."""

from pathlib import Path

from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QDialog

from fleetslice import calibration, engine, scene
from fleetslice.gui.friendly import explain
from fleetslice.gui.slicing import Result
from fleetslice.gui.tower import TowerDialog

PREPARE, PREVIEW, DEVICE = 0, 1, 2


class Jobs:
    """Mixed into the main window."""

    def set_result(self, result: Result | None) -> None:
        if self.result:
            self.result.discard()
        self.result = result
        self.preview.set_result(result)
        self.device.set_result(result)
        if not result and self.tabs.checkedId() == PREVIEW:
            self.show_tab(PREPARE)
        self.update_actions()

    def show_device(self, tab: str) -> None:
        self.show_tab(DEVICE)
        self.device.show_panel(tab)

    def slice_or_cancel(self) -> None:
        if self.slicer.busy:
            self.slicer.cancel()
            self.say("Slicing cancelled. Press Slice plate to start again.")
            self.update_actions()
        else:
            self.slice()

    def slice(self) -> None:
        objects = self.document.plate.objects
        if not objects:
            return
        stem = Path(objects[0].name).stem or "plate"
        name = f"{stem}.gcode" if len(objects) == 1 else f"{stem}-plate.gcode"
        self.start_slice(self.document.plate, name)

    def start_slice(self, plate: scene.Plate, name: str, postprocess=None, overrides=None) -> None:
        if self.slicer.busy or not (self.executable and self.sidebar.ready()):
            return
        # A value typed but not yet entered must be in this slice, not cancel it later.
        focused = QApplication.focusWidget()
        if isinstance(focused, QAbstractSpinBox):
            focused.interpretText()
        current = self.sidebar.current()
        job = engine.Job(
            model=plate,
            machine=current.printer,
            process=current.process,
            filaments=current.filaments,
            colours=current.colours,
            plate=current.plate,
            overrides=self.sidebar.slicing_overrides() | (overrides or {}),
            filament_overrides=current.filament_overrides,
        )
        self.set_result(None)
        self.show_tab(PREPARE)
        try:
            self.slicer.start(self.executable, self.profiles, job, name, postprocess)
        except (engine.EngineError, OSError, ValueError) as error:
            self.say_error(str(error))
        else:
            self.say("Slicing…")
        self.update_actions()

    def sliced(self, result: Result) -> None:
        self.set_result(result)
        self.say("Sliced. Check the preview, then Export G-code, or open Device to send "
                 "it to a printer." + (f" {result.warning}" if result.warning else ""))
        self.show_tab(PREVIEW)

    def say_error(self, message: str) -> None:
        """A plain explanation, with the engine's own words one click away."""
        plain = explain(message)
        self.say(plain)
        if plain != message:
            self.show_details(message)

    def slice_failed(self, message: str) -> None:
        self.say_error(message)
        self.update_actions()

    def temperature_range(self, toolhead: int) -> tuple[int, int]:
        profile = self.sidebar.resolved_filament(toolhead)

        def value(key: str, default: int) -> int:
            found = profile.get(key, default)
            found = found[0] if isinstance(found, list) else found
            return int(float(found)) or default

        return (
            value("nozzle_temperature_range_high", 230),
            value("nozzle_temperature_range_low", 190),
        )

    def temperature_tower(self) -> None:
        names = [box.currentText() for box in self.sidebar.filaments]
        dialog = TowerDialog(names, self.temperature_range, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.slice_tower(dialog.values(), dialog.head())

    def slice_tower(self, values: list[int], toolhead: int) -> None:
        """Slice a separate plate holding only the tower; the user's plate is not touched."""
        plate = scene.Plate(self.document.plate.bed)
        plate.add(calibration.tower(len(values)), "temperature tower", toolhead)
        self.start_slice(
            plate,
            f"temperature-tower-{values[0]}-{values[-1]}.gcode",
            lambda text: calibration.set_temperatures(text, values),
            {"enable_support": "0"},
        )
