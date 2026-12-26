"""Adding models, projects and G-code export."""

import shutil
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from fleetslice import mesh, package, presets
from fleetslice.gui import recent
from fleetslice.gui.jobs import PREPARE
from fleetslice.gui.print_dialog import PrintDialog

MODEL_FILTER = "Models (*.stl *.obj *.3mf *.STL *.OBJ *.3MF)"
PROJECT_FILTER = "fleetslice project (*.fleetslice)"
_DROPPABLE = (*mesh.SUFFIXES, ".fleetslice")


class Files:
    """Mixed into the main window."""

    def choose_models(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add models", self.settings.value("folder", ""), MODEL_FILTER
        )
        if paths:
            self.settings.setValue("folder", str(Path(paths[0]).parent))
            self.open_paths([Path(path) for path in paths])

    def open_paths(self, paths: list[Path]) -> None:
        if self.slicer.busy:
            return
        added, failed = [], []
        for path in paths:
            if path.suffix.lower() == ".fleetslice":
                self.open_project(path)
                return
            try:
                parts = mesh.load(path)  # read once: large projects take seconds
                if path.suffix.lower() == ".3mf":
                    self.adopt_project(path, parts)
                added += self.document.add_file(path, self.objects.default_toolhead, parts)
            except (mesh.MeshError, OSError) as error:
                failed.append(f"Could not add {path.name}: {error}.")
            else:
                self.remember(path)
        if not paths:
            return
        if added:
            self.show_tab(PREPARE)
            names = ", ".join(item.name for item in added[:4])
            self.say(f"Added {names}{'…' if len(added) > 4 else ''}.")
            if self.auto_action.isChecked():
                self.auto_prepare()
        if failed:
            self.say(" ".join(failed))

    def adopt_project(self, path: Path, parts: list) -> None:
        """Before adding a slicer project: a printer that holds it, its colours and supports.

        Only on an empty window, so that nothing already set up is changed.
        """
        info = mesh.project_info(path)
        if any(p.objects for p in self.document.plates) or not (self.sidebar.ready()):
            return
        if not (info.colours or info.process):
            return
        used = {p.toolhead or 1 for p in parts}
        several = len(used) > 1 or any(p.paint for p in parts)
        u1 = self.sidebar.printer.findText("Snapmaker U1 (0.4 nozzle)")
        if several and self.document.plate.bed.toolheads == 1 and u1 >= 0:
            self.sidebar.printer.setCurrentIndex(u1)
        for index, colour in enumerate(info.colours[: len(self.sidebar.colours)]):
            self.sidebar.set_colour(index, colour)
        if info.process:
            self.sidebar.apply(info.process)

    def dragEnterEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if any(u.toLocalFile().lower().endswith(_DROPPABLE) for u in urls):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls()]
        usable = [p for p in paths if p.suffix.lower() in _DROPPABLE]
        self.open_paths(usable)
        if paths and not usable:
            self.say("Only STL, OBJ, 3MF and .fleetslice files can be added.")

    def remember(self, path: Path) -> None:
        recent.add(self.settings, [path])
        self.recent_changed()

    def new_plate(self) -> None:
        self.document.new()
        self.project_path = None
        self.mark_saved()
        self.say("New plate. Undo brings the objects back.")

    def choose_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open project", "", PROJECT_FILTER)
        if path:
            self.open_project(Path(path))

    def open_project(self, path: Path) -> None:
        if self.profiles is None:
            self.say("Locate Snapmaker Orca before opening a project.")
            return
        try:
            project = presets.load_project(path)
        except presets.PresetError as error:
            self.say(str(error))
            return
        problems = [f"{name} is not available" for name in self.sidebar.restore(project.settings)]
        self.objects.set_default_toolhead(self.sidebar.default_toolhead)
        problems += self.document.open_project(project)
        # Saving over a project that loaded only in part would lose the rest of it.
        self.project_path = None if problems else path
        self.remember(path)
        self.mark_saved()
        self.show_tab(PREPARE)
        self.say(f"Opened {path.name}. " + "; ".join(problems))

    def save_project(self, ask: bool = False) -> None:
        path = self.project_path
        if ask or path is None:
            chosen, _ = QFileDialog.getSaveFileName(
                self, "Save project", str(path or "plate.fleetslice"), PROJECT_FILTER
            )
            if not chosen:
                return
            path = Path(chosen)
            if path.suffix.lower() != ".fleetslice":
                path = path.with_name(f"{path.name}.fleetslice")
                # The dialog only asked about the name as typed.
                if path.exists() and not self._confirm(f"Replace {path.name}?"):
                    return
        self.write_project(path)

    def write_project(self, path: Path) -> None:
        try:
            presets.save_project(path, self.document.project(self.sidebar.current()))
        except OSError as error:
            self.say(str(error))
        else:
            self.project_path = path
            self.mark_saved()
            self.remember(path)
            self.say(f"Saved {path}. The project refers to the model files; keep them.")

    def _confirm(self, question: str) -> bool:
        answer = QMessageBox.question(self, "Save project", question)
        return answer == QMessageBox.StandardButton.Yes

    # Unsaved changes

    def _state(self) -> tuple:
        """What saving a project would keep. Settings count only for an open project;
        otherwise they are restored on the next start anyway."""
        project = self.document.project(None)
        settings = None
        if self.project_path and self.sidebar.ready():
            settings = self.sidebar.current()
        return project.models, project.objects, settings

    def mark_saved(self) -> None:
        self._saved = self._state()

    def unsaved(self) -> bool:
        return bool(self.document.plate.objects) and self._state() != self._saved

    def confirm_close(self) -> bool:
        """Ask what to do with unsaved changes. False keeps the window open."""
        if not self.unsaved():
            return True
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "Unsaved changes", "Save the changes to the plate before closing?",
            buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save,
        )
        if answer == buttons.Save:
            self.save_project()
            return not self.unsaved()
        return answer == buttons.Discard

    def print_plate(self) -> None:
        """The guided way to a printer: check it, check the filament, send the file."""
        if not self.result or self.slicer.busy:
            return
        materials = []
        for head in self.model_heads():
            kinds = self.sidebar.resolved_filament(head).get("filament_type") or [""]
            materials.append(str(kinds[0]))
        PrintDialog(self, self.result, materials, list(self.model_heads())).exec()

    def export(self) -> None:
        if not self.result:
            return
        folder = Path(self.settings.value("folder", "") or Path.home())
        suffix = package.SUFFIX if package.is_package(Path(self.result.name)) else ".gcode"
        kind = "Bambu Lab print file" if suffix == package.SUFFIX else "G-code"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export G-code", str(folder / self.result.name), f"{kind} (*{suffix})"
        )
        if path:
            # A Bambu Lab printer only takes the file under its full ending.
            if suffix == package.SUFFIX and not path.lower().endswith(suffix):
                path = path.removesuffix(".3mf").removesuffix(".gcode") + suffix
            self.write_gcode(Path(path))

    def write_gcode(self, path: Path) -> None:
        # Swapped into place, so a failed copy cannot leave half a print file.
        partial = path.with_name(f".{path.name}.part")
        try:
            try:
                shutil.copyfile(self.result.gcode, partial)
                partial.replace(path)
            finally:
                partial.unlink(missing_ok=True)
        except OSError as error:
            self.say(str(error))
        else:
            self.say(f"Saved {path}")
