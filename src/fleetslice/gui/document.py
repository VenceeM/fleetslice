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
        self.plates = [scene.Plate()]
        self.index = 0  # the plate being edited
        self.selected: scene.PlateObject | None = None
        self._histories: list[tuple[list, list]] = [([], [])]  # undo and redo of each plate
        self._undo, self._redo = self._histories[0]
        self._before: tuple | None = None

    # Plates

    @property
    def plate(self) -> scene.Plate:
        return self.plates[self.index]

    def switch(self, index: int) -> None:
        if not 0 <= index < len(self.plates):
            return
        self._histories[self.index] = self._undo, self._redo
        self.index, self.selected, self._before = index, None, None
        self._undo, self._redo = self._histories[index]
        self.changed.emit()
        self.selection_changed.emit()

    def add_plate(self) -> None:
        self.plates.append(scene.Plate(self.plate.bed))
        self._histories.append(([], []))
        self.switch(len(self.plates) - 1)

    def remove_plate(self) -> None:
        """Take away the current plate; the only one is emptied instead."""
        if len(self.plates) == 1:
            self.clear()
            return
        del self.plates[self.index], self._histories[self.index]
        self.index = min(self.index, len(self.plates) - 1)
        self.selected, self._before = None, None
        self._undo, self._redo = self._histories[self.index]
        self.changed.emit()
        self.selection_changed.emit()

    def set_plates(self, plates: list[scene.Plate], index: int = 0) -> None:
        """Replace all the plates."""
        self.plates = plates or [scene.Plate(self.plate.bed)]
        self._histories = [([], []) for _ in self.plates]
        self.index = min(max(index, 0), len(self.plates) - 1)
        self.selected, self._before = None, None
        self._undo, self._redo = self._histories[self.index]
        self.changed.emit()
        self.selection_changed.emit()

    def set_bed(self, bed: scene.Bed) -> None:
        for plate in self.plates:
            plate.bed = bed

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

    def add_file(
        self, path: Path, toolhead: int = 1, parts: list | None = None
    ) -> list[scene.PlateObject]:
        """Add a model, or each plate of a project to a plate of its own.

        Raises mesh.MeshError or OSError.
        """
        groups: dict[int, list] = {}
        for number, part in enumerate(parts or mesh.load(path)):
            groups.setdefault(part.plate, []).append((number, part))
        if len(groups) == 1:
            with self.editing() as plate:
                added = plate.load(path, toolhead, next(iter(groups.values())))
            self.select(added[-1])
            return added
        added, first = [], None
        for key in sorted(groups):
            if self.plate.objects:
                self.add_plate()
            first = self.index if first is None else first
            with self.editing() as plate:
                added += plate.load(path, toolhead, groups[key])
        self.switch(first)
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

    def new(self) -> None:
        """Back to one empty plate; a lone plate's objects can still be undone."""
        if len(self.plates) == 1:
            self.clear()
        else:
            self.set_plates([scene.Plate(self.plate.bed)])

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
        for number, item in ((n, o) for n, p in enumerate(self.plates) for o in p.objects):
            if item.source is None:
                continue
            path, part = item.source
            if path not in models:
                models.append(path)
            placements.append(presets.Placement(
                models.index(path), part, item.name, item.x, item.y,
                item.rotation, item.scale, item.mirrored, item.toolhead, item.paint,
                item.settings, item.cuts, number,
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
        count = 1 + max((p.plate for p in project.objects), default=0)
        self.set_plates([scene.Plate(self.plate.bed) for _ in range(count)])
        if not project.objects:
            for number in parts:
                self.plate.load(project.models[number])
        for p in project.objects:
            if p.part >= len(parts.get(p.model, [])):
                problems.append(f"{p.name} is missing")
                continue
            part = parts[p.model][p.part]
            try:
                triangles = cut.replay(part.triangles, p.cuts)
            except cut.CutError as error:
                problems.append(f"{p.name} could not be cut again: {error}")
                continue
            codes = {face: code for face, code in p.paint.items() if face < len(triangles)}
            if len(codes) != len(p.paint):
                problems.append(f"some painting of {p.name} no longer fits its model")
            held = (triangles, part.supports) if part.supports and not p.cuts else None
            self.plates[p.plate].objects.append(scene.PlateObject(
                p.name, triangles, p.x, p.y, p.rotation, p.scale, p.mirrored, p.toolhead,
                (project.models[p.model].resolve(), p.part), codes, dict(p.settings), p.cuts,
                supports=held,
            ))
        self.changed.emit()
        return problems
