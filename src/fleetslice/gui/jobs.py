"""Starting slices, keeping their results, and the calibration job."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QDialog

from fleetslice import calibration, engine, scene
from fleetslice.gui.friendly import explain
from fleetslice.gui.slicing import Result
from fleetslice.gui.tower import TowerDialog

PREPARE, PREVIEW, DEVICE = 0, 1, 2


class Jobs:
    """Mixed into the main window."""

    # Each plate keeps its own slice, under id(plate); 0 holds one of no plate (a tower).

    def show_result(self, result: Result | None) -> None:
        """Preview, export and print this slice."""
        self.result = result
        self.preview.set_result(result)
        self.device.set_result(result)
        if not result and self.tabs.checkedId() == PREVIEW:
            self.show_tab(PREPARE)
        self.update_actions()

    def drop_slices(self, keys: list[int] | None = None) -> None:
        """Forget slices, all of them unless told which."""
        for key in list(self.slices) if keys is None else keys:
            if found := self.slices.pop(key, None):
                found[2].discard()
                if found[2] is self.result:
                    self.show_result(None)

    def current_slice(self) -> Result | None:
        found = self.slices.get(id(self.document.plate)) or self.slices.get(0)
        return found and found[2]

    def slice_of(self, plate: scene.Plate) -> Result | None:
        found = self.slices.get(id(plate))
        return found and found[2]

    @staticmethod
    def plate_state(plate: scene.Plate) -> tuple:
        """What a slice of this plate depends on, apart from the settings."""
        return plate.bed, [
            (id(o.triangles), o.x, o.y, o.rotation, o.scale, o.mirrored, o.toolhead,
             dict(o.paint), dict(o.settings), id(o.supports and o.supports[1]), o.name)
            for o in plate.objects
        ]

    def forget_changed_plates(self) -> None:
        """G-code made before a change must not be exported or uploaded by mistake."""
        stale = [
            key for key, (plate, state, _) in self.slices.items()
            if not any(p is plate for p in self.document.plates)
            or self.plate_state(plate) != state
        ]
        dropped = bool(stale)
        self.drop_slices(stale)
        if self.slicer.busy and (
            self.slicing is None
            or not any(p is self.slicing[0] for p in self.document.plates)
            or self.plate_state(self.slicing[0]) != self.slicing[1]
        ):
            self.stop_slicing("The plate changed.")
            dropped = True
        if dropped:
            self.say("The plate changed. Slice again.")
        if self.current_slice() is not self.result:
            self.show_result(self.current_slice())

    def stop_slicing(self, why: str) -> None:
        self.slicer.cancel()
        self.slicing = None
        self._end_queue(why)
        self.update_actions()

    def slice_all(self, done: Callable[[str], None] | None = None) -> None:
        """Slice every plate that needs it, one after another. done gets "" or the problem."""
        if self.slicer.busy or self.waiting:
            if done:
                done("Wait for slicing to finish.")
            return
        plates = [p for p in self.document.plates if p.objects and not self.slice_of(p)]
        bad = [p for p in plates if p.problems()]
        if bad or not (self.executable and self.sidebar.ready()):
            why = (f"Plate {self.plate_number(bad[0])}: {bad[0].problems()[0]}" if bad
                   else "Choose the printer and filament first.")
            self.say(why)
            if done:
                done(why)
            return
        self.queue, self.waiting = plates, done
        self._next_in_queue()

    def plate_number(self, plate: scene.Plate) -> int:
        return next(n for n, p in enumerate(self.document.plates, 1) if p is plate)

    def _next_in_queue(self) -> None:
        if not self.queue:
            self._end_queue("")
            return
        plate = self.queue.pop(0)
        self.start_slice(plate, self.slice_name(plate))
        if not self.slicer.busy:  # it could not be started, and why has been said
            self._end_queue(f"Plate {self.plate_number(plate)} could not be sliced.")
        else:
            self.say(f"Slicing plate {self.plate_number(plate)}…")

    def _end_queue(self, why: str) -> None:
        self.queue = []
        done, self.waiting = self.waiting, None
        if done:
            done(why)

    def slice_name(self, plate: scene.Plate) -> str:
        stem = Path(plate.objects[0].name).stem or "plate"
        if len(self.document.plates) > 1:
            return f"{stem}-plate{self.plate_number(plate)}.gcode"
        return f"{stem}.gcode" if len(plate.objects) == 1 else f"{stem}-plate.gcode"

    def show_device(self, tab: str) -> None:
        self.show_tab(DEVICE)
        self.device.show_panel(tab)

    def slice_or_cancel(self) -> None:
        if self.slicer.busy:
            self.stop_slicing("Slicing was cancelled.")
            self.say("Slicing cancelled. Press Slice plate to start again.")
        else:
            self.slice()

    def slice(self) -> None:
        if self.document.plate.objects:
            self.start_slice(self.document.plate, self.slice_name(self.document.plate))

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
        ours = any(p is plate for p in self.document.plates)
        self.drop_slices([id(plate) if ours else 0])
        self.slicing = (plate, self.plate_state(plate)) if ours else None
        self.show_tab(PREPARE)
        try:
            self.slicer.start(self.executable, self.profiles, job, name, postprocess)
        except (engine.EngineError, OSError, ValueError) as error:
            self.say_error(str(error))
        else:
            self.say("Slicing…")
        self.update_actions()

    def sliced(self, result: Result) -> None:
        plate, state = self.slicing or (None, None)
        self.slicing = None
        key = id(plate) if plate else 0
        self.drop_slices([key])
        self.slices[key] = plate, state, result
        if self.current_slice() is not self.result:
            self.show_result(self.current_slice())
        self.update_actions()
        warning = f" {result.warning}" if result.warning else ""
        if self.queue:
            self._next_in_queue()
            return
        if self.waiting:
            self.say("All plates are sliced." + warning)
            self._end_queue("")
            return
        self.say("Sliced. Check the preview, then Export G-code, or open Device to send "
                 "it to a printer." + warning)
        if self.result is result:
            self.show_tab(PREVIEW)

    def say_error(self, message: str) -> None:
        """A plain explanation, with the engine's own words one click away."""
        plain = explain(message)
        self.say(plain)
        if plain != message:
            self.show_details(message)

    def slice_failed(self, message: str) -> None:
        self.slicing = None
        self.say_error(message)
        self._end_queue(explain(message))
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
