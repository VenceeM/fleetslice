"""Adding models, projects and G-code export."""

import shutil
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from printbridge import mesh, presets
from printbridge.gui.jobs import PREPARE

MODEL_FILTER = "Models (*.stl *.obj *.3mf *.STL *.OBJ *.3MF)"
PROJECT_FILTER = "printbridge project (*.pbproj)"
_DROPPABLE = (*mesh.SUFFIXES, ".pbproj")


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
            if path.suffix.lower() == ".pbproj":
                self.open_project(path)
                return
            try:
                added += self.document.add_file(path, self.objects.default_toolhead)
            except (mesh.MeshError, OSError) as error:
                failed.append(str(error))
        if added:
            self.show_tab(PREPARE)
            names = ", ".join(item.name for item in added[:4])
            self.say(f"Added {names}{'…' if len(added) > 4 else ''}.")
        if failed:
            self.say(" ".join(failed))

    def dragEnterEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if any(u.toLocalFile().lower().endswith(_DROPPABLE) for u in urls):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls()]
        self.open_paths([p for p in paths if p.suffix.lower() in _DROPPABLE])

    def new_plate(self) -> None:
        self.document.clear()
        self.project_path = None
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
        self.project_path = path
        self.show_tab(PREPARE)
        self.say(f"Opened {path.name}. " + "; ".join(problems))

    def save_project(self, ask: bool = False) -> None:
        path = self.project_path
        if ask or path is None:
            chosen, _ = QFileDialog.getSaveFileName(
                self, "Save project", str(path or "plate.pbproj"), PROJECT_FILTER
            )
            if not chosen:
                return
            path = Path(chosen)
            if path.suffix.lower() != ".pbproj":
                path = path.with_name(f"{path.name}.pbproj")
        self.write_project(path)

    def write_project(self, path: Path) -> None:
        try:
            presets.save_project(path, self.document.project(self.sidebar.current()))
        except OSError as error:
            self.say(str(error))
        else:
            self.project_path = path
            self.say(f"Saved {path}. The project refers to the model files; keep them.")

    def export(self) -> None:
        if not self.result:
            return
        folder = Path(self.settings.value("folder", "") or Path.home())
        path, _ = QFileDialog.getSaveFileName(
            self, "Export G-code", str(folder / self.result.name), "G-code (*.gcode)"
        )
        if path:
            self.write_gcode(Path(path))

    def write_gcode(self, path: Path) -> None:
        try:
            shutil.copyfile(self.result.gcode, path)
        except OSError as error:
            self.say(str(error))
        else:
            self.say(f"Saved {path}")
