"""The plate being edited, its selection and the undo history."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from fleetslice import cut, mesh, presets, scene, schema

HISTORY = 100


class Document(QObject):
    changed = Signal()  # objects were added, removed or altered
    selection_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.plate = scene.Plate()
        self.selected: scene.PlateObject | None = None
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._before: tuple | None = None

    # Selection

    def select(self, item: scene.PlateObject | None) -> None:
        if item is not self.selected:
            self.selected = item
            self.selection_changed.emit()

    # History

    def _snapshot(self) -> tuple:
        objects = self.plate.objects
        index = objects.index(self.selected) if self.selected in objects else None
        return tuple(replace(item) for item in objects), index

    @staticmethod
    def _signature(snapshot: tuple) -> tuple:
        return tuple(
            (id(o.triangles), id(o.paint), o.name, o.x, o.y, o.rotation, o.scale, o.mirrored,
             o.toolhead, tuple(sorted(o.settings.items())))
            for o in snapshot[0]
        )

    def begin(self) -> None:
        """Start a change made in several steps, such as a drag."""
        self._before = self._snapshot()

    def commit(self) -> None:
        before, self._before = self._before, None
        if before is None or self._signature(before) == self._signature(self._snapshot()):
            return
        self._undo = [*self._undo[-HISTORY + 1 :], before]
        self._redo.clear()
        self.changed.emit()

    @contextmanager
    def editing(self) -> Iterator[scene.Plate]:
        """Change the plate as one undoable step."""
        self.begin()
        try:
            yield self.plate
        finally:
            if self.selected not in self.plate.objects:
                self.select(None)
            self.commit()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        self._travel(self._undo, self._redo)

    def redo(self) -> None:
        self._travel(self._redo, self._undo)

    def _travel(self, source: list, target: list) -> None:
        if not source:
            return
        target.append(self._snapshot())
        objects, index = source.pop()
        self._before = None  # a drag or stroke under way no longer has a starting point
        self.plate.objects = [replace(item) for item in objects]
        self.selected = None if index is None else self.plate.objects[index]
        self.changed.emit()
        self.selection_changed.emit()

    # Editing

    def add_file(self, path: Path, toolhead: int = 1) -> list[scene.PlateObject]:
        """Raises mesh.MeshError or OSError."""
        with self.editing() as plate:
            added = plate.load(path, toolhead)
        self.select(added[-1])
        return added

    def duplicate(self) -> None:
        if self.selected:
            with self.editing() as plate:
                copy = plate.duplicate(self.selected)
            self.select(copy)

    def delete(self) -> None:
        if self.selected:
            with self.editing() as plate:
                plate.remove(self.selected)

    def clear(self) -> None:
        with self.editing() as plate:
            plate.objects = []

    def move(self, x: float, y: float) -> None:
        if self.selected:
            with self.editing():
                self.selected.x, self.selected.y = x, y

    def lay_flat(self, item: scene.PlateObject, face: int) -> None:
        with self.editing():
            item.lay_flat(item.face_normal(face))

    def set_settings(self, item: scene.PlateObject, settings: dict[str, str]) -> None:
        with self.editing():
            item.settings = schema.object_values(settings)

    def cut(self, item: scene.PlateObject, axis: int, distance: float, keep: str) -> int:
        """Replace an object by its parts either side of a plane, as one undoable step.

        distance is from the object's lower, left or front side. keep is cut.BOTH, cut.LOW
        or cut.HIGH. Returns how many painted triangles lost their paint. Raises cut.CutError.
        """
        parts, lost = cut.parts(item, axis, distance, keep)
        with self.editing() as plate:
            index = plate.objects.index(item)
            plate.objects[index : index + 1] = parts
            if len(parts) == 2:
                plate.settle(parts[1])
        self.select(parts[0])
        return lost

    # Projects

    def project(self, settings: presets.Preset) -> presets.Project:
        models: list[Path] = []
        placements = []
        for item in self.plate.objects:
            if item.source is None:
                continue
            path, part = item.source
            if path not in models:
                models.append(path)
            placements.append(presets.Placement(
                models.index(path), part, item.name, item.x, item.y,
                item.rotation, item.scale, item.mirrored, item.toolhead, item.paint,
                item.settings, item.cuts,
            ))
        return presets.Project(settings, tuple(models), tuple(placements))

    def open_project(self, project: presets.Project) -> list[str]:
        """Replace the plate. Returns what could not be loaded."""
        problems: list[str] = []
        parts: dict[int, list[mesh.Part]] = {}
        for number, path in enumerate(project.models):
            try:
                parts[number] = mesh.load(path)
            except (mesh.MeshError, OSError) as error:
                problems.append(f"{path.name}: {error}")
        with self.editing() as plate:
            plate.objects = []
            if not project.objects:
                for number in parts:
                    plate.load(project.models[number])
            for p in project.objects:
                if p.part >= len(parts.get(p.model, [])):
                    problems.append(f"{p.name} is missing")
                    continue
                try:
                    triangles = cut.replay(parts[p.model][p.part].triangles, p.cuts)
                except cut.CutError as error:
                    problems.append(f"{p.name} could not be cut again: {error}")
                    continue
                codes = {face: code for face, code in p.paint.items() if face < len(triangles)}
                if len(codes) != len(p.paint):
                    problems.append(f"some painting of {p.name} no longer fits its model")
                plate.objects.append(scene.PlateObject(
                    p.name, triangles, p.x, p.y, p.rotation, p.scale, p.mirrored, p.toolhead,
                    (project.models[p.model].resolve(), p.part), codes, dict(p.settings), p.cuts,
                ))
        return problems
