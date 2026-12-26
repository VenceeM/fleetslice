"""The main window: Prepare, Preview and Device, around one plate."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fleetslice import checks, cut, engine, orders, paint, presets, scene
from fleetslice.gui import advice, theme
from fleetslice.gui.business import BusinessWindow
from fleetslice.gui.chrome import Chrome
from fleetslice.gui.comfort import Comfort
from fleetslice.gui.device import DevicePage
from fleetslice.gui.dialogs import CutDialog, ObjectDialog
from fleetslice.gui.document import Document
from fleetslice.gui.files import Files
from fleetslice.gui.jobs import DEVICE, PREPARE, PREVIEW, Jobs
from fleetslice.gui.model_tools import ModelTools
from fleetslice.gui.notices import NoticePanel
from fleetslice.gui.objects import ObjectPanel
from fleetslice.gui.paint_mode import PaintMode
from fleetslice.gui.preview import Preview
from fleetslice.gui.sidebar import Sidebar
from fleetslice.gui.simulate import SimulateWindow
from fleetslice.gui.slicing import Result, Slicer
from fleetslice.gui.viewport import Viewport
from fleetslice.gui.widgets import scrolling
from fleetslice.gui.workers import Workers


class Window(Comfort, Chrome, Files, Jobs, ModelTools, QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("fleetslice")
        self.business: BusinessWindow | None = None
        self.simulation: SimulateWindow | None = None
        self.settings = QSettings("fleetslice", "fleetslice")
        self.settings.setValue("theme", theme.apply(str(self.settings.value("theme", "dark"))))
        self._dress()
        self.resize(1360, 860)
        self.setAcceptDrops(True)
        self.had_saved_settings = presets.load_last() is not None
        self.result: Result | None = None  # the shown slice
        self.slices: dict = {}  # see Jobs
        self.slicing: tuple | None = None
        self.queue: list = []
        self.waiting = None
        self.project_path: Path | None = None
        self._check_cache: dict = {}
        self._check_run = 0

        self.document = Document()
        self.sidebar = Sidebar()
        self.objects = ObjectPanel(self.document)
        self.sidebar.tabs.addTab(scrolling(self.objects), "Objects")
        self.view = Viewport()
        self.paint_mode = PaintMode(self.document, self.view)
        self.sidebar.model_heads = self.model_heads
        self.notices = NoticePanel()
        self.preview = Preview(self.view)
        self.device = DevicePage()
        self.slicer = Slicer(self)
        self.workers = Workers(self)
        self.checker = QTimer(self, singleShot=True, interval=200)
        self.checker.timeout.connect(self.run_checks)

        self._make_actions()
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._top_bar())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._workspace())
        self.pages.addWidget(self.device)
        root.addWidget(self.pages, 1)
        root.addLayout(self._status_bar())
        self.setCentralWidget(central)

        self.document.changed.connect(self.plate_changed)
        self.document.selection_changed.connect(self.selection_changed)
        self.document.changed.connect(self.show_plates)
        self.sidebar.changed.connect(self.settings_changed)
        self.sidebar.printer_changed.connect(self.printer_changed)
        self.sidebar.notice.connect(self.say)
        self.objects.settings_requested.connect(self.object_settings)
        self.objects.new_toolhead.currentIndexChanged.connect(self._default_toolhead)
        self.view.picked.connect(self.document.select)
        self.view.drag_started.connect(self.document.begin)
        self.view.dragged.connect(self.drag)
        self.view.drag_finished.connect(self.drag_finished)
        self.view.face_picked.connect(self.lay_flat)
        self.view.nudged.connect(self.nudge)
        self.paint_mode.redraw.connect(self.draw_objects)
        self.paint_mode.message.connect(self.say)
        self.paint_mode.done.connect(lambda: self.set_painting(False))
        self.notices.apply_requested.connect(self.sidebar.apply)
        self.notices.repair_requested.connect(self.repair_open_meshes)
        self.slicer.finished.connect(self.sliced)
        self.slicer.failed.connect(self.slice_failed)

        self.show_tab(PREPARE)
        self.load_engine(self.settings.value("orca"))
        self.light_action.setChecked(self.settings.value("theme") == "light")
        self.set_simple(str(self.settings.value("simple", "false")).lower() == "true")
        self.set_auto_prepare(str(self.settings.value("auto_prepare", "false")).lower() == "true")
        self.recent_changed()
        self.mark_saved()
        self.refresh_scene()
        self.update_actions()
        # Or the first size is worked out before the style sheet has made the buttons smaller.
        for widget in self.findChildren(QWidget):
            widget.ensurePolished()
        for layout in self.findChildren(QLayout):
            layout.invalidate()
        self.fit_to_width()

    # Engine and settings

    @property
    def executable(self) -> Path | None:
        return self.sidebar.executable

    @property
    def profiles(self) -> engine.Profiles | None:
        return self.sidebar.profiles

    def open_simulation(self) -> None:
        if not self.simulation:
            self.simulation = SimulateWindow(
                lambda: self.result and (self.result.paths, self.result.filaments,
                                         self.result.name),
                self.sidebar.printer.currentText, self,
            )
        self.simulation.refresh()
        self.simulation.show()
        self.simulation.raise_()

    def open_business(self) -> None:
        if not self.business:
            self.business = BusinessWindow(
                orders.Book(), lambda: self.document.plate.bed, self.quote_figures,
                self._show_batch_plates, self,
            )
        self.business.orders.refresh()
        self.business.show()
        self.business.raise_()

    def quote_figures(self, done: Callable[[list, str], None]) -> None:
        """Slice what needs it, then give (plate number, grams, hours) for every plate."""

        def finished(problem: str) -> None:
            figures = []
            for number, plate in enumerate(self.document.plates, 1):
                if plate.objects and (found := self.slice_of(plate)):
                    paths = found.paths
                    hours = (paths.time_seconds or 0) / 3600
                    figures.append((number, sum(paths.tool_grams), hours))
            if not (problem or figures):
                problem = "Add a model to a plate first."
            done(figures, problem)

        self.slice_all(finished)

    def _show_batch_plates(self, plates: list[scene.Plate], index: int) -> None:
        if self.slicer.busy:
            self.say("Wait for slicing to finish.")
            return
        if any(p.objects for p in self.document.plates) and not self._confirm(
            "Replace the plates in the main window with the name plates?"
        ):
            return
        bed = self.document.plate.bed
        self.document.set_plates(
            [scene.Plate(bed, [replace(item) for item in p.objects]) for p in plates], index
        )
        self.show_tab(PREPARE)

    def load_engine(self, chosen: str | None) -> None:
        try:
            self.sidebar.set_engines(engine.load_engines(chosen))
        except (engine.EngineError, OSError, ValueError, KeyError) as error:
            self.say_error(str(error))
        else:
            self.say("Add or drop a model to begin.")
            if last := presets.load_last():
                missing = self.sidebar.restore(last)
                self.objects.set_default_toolhead(self.sidebar.default_toolhead)
                if missing:
                    self.say("Some saved settings are no longer available: " + ", ".join(missing))
        self.locate_button.setVisible(self.executable is None)
        self.update_actions()

    def choose_engine(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Snapmaker Orca program")
        if path:
            self.settings.setValue("orca", path)
            self.load_engine(path)

    def show_plates(self) -> None:
        """Bring the plate tabs in line with the document."""
        bar, count = self.plate_tabs, len(self.document.plates)
        bar.blockSignals(True)
        while bar.count() < count:
            bar.addTab("")
        while bar.count() > count:
            bar.removeTab(bar.count() - 1)
        for index, plate in enumerate(self.document.plates):
            bar.setTabText(index, f"Plate {index + 1} ({len(plate.objects)})")
        bar.setCurrentIndex(self.document.index)
        bar.blockSignals(False)
        self.remove_plate_button.setEnabled(count > 1)
        self.slice_all_button.setVisible(count > 1)

    def add_plate(self) -> None:
        if not self.slicer.busy:
            self.document.add_plate()

    def remove_plate(self) -> None:
        if self.slicer.busy:
            return
        if not self.document.plate.objects or self._confirm(
            f"Remove plate {self.document.index + 1} and everything on it?"
        ):
            self.document.remove_plate()

    def _default_toolhead(self, index: int) -> None:
        self.sidebar.default_toolhead = index + 1

    def printer_changed(self) -> None:
        try:
            self.document.set_bed(scene.Bed.from_machine(self.sidebar.machine()))
        except (engine.EngineError, KeyError, ValueError) as error:
            self.say(f"This printer profile cannot be used; choose another. ({error})")
            return
        self.view.set_bed(self.document.plate.bed)
        self.objects.set_toolheads(self.document.plate.bed.toolheads)
        if self.document.plate.bed.toolheads == 1:
            self.set_painting(False)

    def model_heads(self) -> list[int]:
        """Toolheads the objects print with, support aside."""
        if self.document.plate.bed.toolheads == 1:
            return [1]
        used = set().union(*(paint.used(item) for item in self.document.plate.objects))
        return sorted(head for head in used if 1 <= head <= scene.TOOLHEADS) or [1]

    def draw_objects(self, bad: set[int] = frozenset()) -> None:
        # While painting, the selection is not tinted: it would falsify the colours.
        selected = None if self.view.painting else self.document.selected
        colours = self.sidebar.colours
        if self.document.plate.bed.toolheads == 1:  # everything prints in the one filament
            colours = colours[:1] * len(colours)
        others = {id(o) for p in self.document.plates for o in p.objects}
        self.view.show_objects(self.document.plate.objects, selected, colours, bad, others)

    def settings_changed(self) -> None:
        self.invalidate("Settings changed. Slice again.")
        self.refresh_scene()

    def plate_changed(self) -> None:
        self.forget_changed_plates()
        self.refresh_scene()

    def selection_changed(self) -> None:
        if self.document.selected and not self.view.painting:
            self.sidebar.tabs.setCurrentIndex(1)
        self.refresh_scene()

    def invalidate(self, reason: str) -> None:
        """The settings changed, so no slice of any plate still holds."""
        busy = self.slicer.busy  # it is slicing what was there before the change
        if busy:
            self.stop_slicing(reason)
        if busy or self.slices:
            self.drop_slices()
            self.say(reason)

    # Scene and warnings

    def process_settings(self) -> dict:
        return self.sidebar.resolved_process() if self.sidebar.ready() else {}

    def refresh_scene(self) -> None:
        plate = self.document.plate
        process = self.process_settings()
        bad = {id(item) for item in plate.out_of_bounds()}
        bad |= {id(item) for pair in plate.overlaps() for item in pair}
        self.draw_objects(bad)
        self.paint_mode.set_colours(self.sidebar.colours)
        self.sidebar.update_support_note()
        area = None
        if plate.objects and process:
            try:
                area = plate.tower_area(process)
            except ValueError:
                area = None
        height = max((item.size[2] for item in plate.objects), default=0)
        self.view.show_tower(area, height)
        self.empty.setVisible(not plate.objects and self.tabs.checkedId() == PREPARE)
        self._place_empty()
        self.checker.start()
        self.update_actions()

    def run_checks(self) -> None:
        self._check_run += 1
        run = self._check_run
        if not (self.sidebar.ready() and self.document.plate.objects):
            self.notices.show_notices([])
            return
        source = self.document.plate
        plate = scene.Plate(source.bed, [replace(item) for item in source.objects])
        try:
            process = self.sidebar.resolved_process()
            filaments = {
                n: self.sidebar.resolved_filament(n) for n in range(1, self.sidebar.toolheads + 1)
            }
        except engine.EngineError as error:
            self.say(str(error))
            return
        plate_type = self.sidebar.plate.currentText()

        def done(found: list[checks.Notice]) -> None:
            if run == self._check_run:
                self.notices.show_notices(found)
                self._show_notice_panel()

        self.workers.run(
            lambda: advice.gather(
                plate, process, filaments.__getitem__, plate_type, self._check_cache
            ),
            done,
            lambda error: self.say(f"Could not check the plate: {error}"),
        )

    def update_actions(self) -> None:
        busy = self.slicer.busy
        document = self.document
        preparing = self.tabs.checkedId() == PREPARE and not busy
        chosen = document.selected is not None
        shaping = preparing and chosen and not self.view.painting and not self.working
        for action, enabled in (
            (self.add_action, not busy),
            (self.new_action, not busy and bool(document.plate.objects)),
            (self.open_project_action, not busy and self.profiles is not None),
            (self.save_project_action, not busy and bool(document.plate.objects)),
            (self.save_as_action, not busy and bool(document.plate.objects)),
            (self.export_action, self.result is not None),
            (self.print_action, self.result is not None and not busy),
            (self.engine_action, not busy),
            (self.undo_action, not busy and document.can_undo()),
            (self.redo_action, not busy and document.can_redo()),
            (self.duplicate_action, preparing and chosen),
            (self.delete_action, preparing and chosen),
            (self.arrange_action, preparing and bool(document.plate.objects)),
            (self.prepare_action, preparing and bool(document.plate.objects)
             and not self.working),
            (self.flat_action, preparing and bool(document.plate.objects)),
            (self.paint_action, preparing and bool(document.plate.objects)
             and document.plate.bed.toolheads > 1),
            (self.cut_action, preparing and chosen and not self.view.painting),
            (self.repair_action, shaping),
            (self.orient_action, shaping),
            (self.settings_action, preparing and chosen and self.sidebar.ready()),
            # The tower rewrites G-code, which is only done for plain G-code printers.
            (self.tower_action, not busy and self.sidebar.ready() and self.executable is not None
             and document.plate.bed.toolheads > 1),
        ):
            action.setEnabled(enabled)
        sliceable = (
            self.sidebar.ready() and self.executable is not None
            and bool(document.plate.objects) and not document.plate.problems()
        )
        self.slice_action.setEnabled(not busy and sliceable)
        self.slice_button.setText("Cancel slicing" if busy else "Slice plate")
        self.slice_button.setEnabled(busy or sliceable)
        self.slice_all_button.setEnabled(not busy and self.sidebar.ready()
                                         and self.executable is not None)
        self.tabs.button(PREVIEW).setEnabled(self.result is not None)
        self.tab_actions[PREVIEW].setEnabled(self.result is not None)
        self.sidebar.setEnabled(not busy)
        self.view.editable = not busy
        if self.view.painting and not (preparing and document.plate.objects):
            self.set_painting(False)
        self.explain_actions()

    # Tabs and editing

    def show_tab(self, index: int) -> None:
        if index == PREVIEW and not self.result:
            index = PREPARE
        self.tabs.button(index).setChecked(True)
        self.pages.setCurrentIndex(1 if index == DEVICE else 0)
        preview = index == PREVIEW
        for widget in self.edit_tools:  # hidden first, or the window grows to fit both
            widget.setVisible(not preview)
        self.view.set_preview(preview)
        self.preview.setVisible(preview)
        self.preview.slider_column.setVisible(preview)
        self._show_notice_panel()
        self.empty.setVisible(index == PREPARE and not self.document.plate.objects)
        if index != PREPARE:
            self.set_painting(False)
        self.flat_action.setChecked(False)
        self.view.laying_flat = False
        self.update_actions()

    def _show_notice_panel(self) -> None:
        self.notices.setVisible(self.tabs.checkedId() == PREPARE and bool(self.notices.notices))

    def set_painting(self, on: bool) -> None:
        if on == self.view.painting:
            self.paint_action.setChecked(on)
            return
        if on:
            self.flat_action.setChecked(False)
            self.view.laying_flat = False
        else:
            self.paint_mode.release()
        self.view.set_painting(on)
        self.paint_mode.setVisible(on)
        self.paint_action.setChecked(on)
        self.refresh_scene()

    def toggle_paint(self) -> None:
        self.set_painting(not self.view.painting)

    def drag(self, dx: float, dy: float) -> None:
        if item := self.document.selected:
            item.x += dx
            item.y += dy
            self.draw_objects()

    def drag_finished(self) -> None:
        self.document.commit()
        self.refresh_scene()

    def nudge(self, dx: float, dy: float) -> None:
        if item := self.document.selected:
            self.document.move(item.x + dx, item.y + dy)

    def arrange(self) -> None:
        with self.document.editing() as plate:
            left = plate.arrange(process=self.process_settings())
        if left:
            self.say("No room for: " + ", ".join(item.name for item in left)
                     + ". Scale them down, or remove some and print them next.")
        else:
            self.say("Arranged.")

    def object_settings(self) -> None:
        item = self.document.selected
        if not (item and self.sidebar.ready() and not self.slicer.busy):
            return
        dialog = ObjectDialog(
            item, self.sidebar.resolved_process(), self.sidebar.machine(), self
        )
        if dialog.exec():
            self.document.set_settings(item, dialog.values())

    def cut_object(self) -> None:
        item = self.document.selected
        if not item or self.slicer.busy:
            return
        dialog = CutDialog(item, self)

        def show() -> None:
            self.view.show_plane(dialog.plane())

        dialog.distance.valueChanged.connect(lambda _: show())
        dialog.axis.currentIndexChanged.connect(lambda _: show())
        show()
        accepted = dialog.exec()
        self.view.show_plane(None)
        if accepted:
            self.apply_cut(item, *dialog.values())

    def apply_cut(self, item: scene.PlateObject, axis: int, distance: float, keep: str) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            lost = self.document.cut(item, axis, distance, keep)
        except cut.CutError as error:
            self.say(f"Not cut: {error}.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        note = f" {lost} painted triangles on the cut lost their paint." if lost else ""
        self.say(f"Cut {item.name}. Check the parts, then slice.{note}")

    def toggle_flat(self) -> None:
        # A button click leaves the action unchanged, the menu and shortcut toggle it.
        on = not self.view.laying_flat
        if on:
            self.set_painting(False)
        self.flat_action.setChecked(on)
        self.view.laying_flat = on
        self.say("Click the face that should rest on the bed. Esc cancels." if on else "")

    def lay_flat(self, item: scene.PlateObject, face: int) -> None:
        self.document.select(item)
        self.document.lay_flat(item, face)
        self.toggle_flat()

    def escape(self) -> None:
        if self.view.laying_flat:
            self.toggle_flat()
        elif self.view.painting:
            self.set_painting(False)
        else:
            self.document.select(None)

    # Closing

    def closeEvent(self, event) -> None:
        if not self.confirm_close():
            event.ignore()
            return
        self.device.shutdown()
        self.slicer.cancel()
        if self.sidebar.ready():
            try:
                presets.save_last(self.sidebar.current())
            except OSError:
                pass
        self.checker.stop()
        self.drop_slices()
        super().closeEvent(event)
