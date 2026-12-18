"""Repair and Auto-orient: worked out on copies, then applied as one undoable step."""

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtWidgets import QMessageBox

from fleetslice import checks, mesh, orient, prepare, repair, scene

BIG = 20_000  # triangles; from here on the work goes to a thread so the window stays usable


class ModelTools:
    """Mixed into the main window."""

    working = ""  # what is being worked out, empty when idle

    def repair_selected(self) -> None:
        if item := self.document.selected:
            self.repair_items([item])

    def repair_open_meshes(self) -> None:
        """The button beside the open-mesh warning."""
        self.repair_items([
            item for item in self.document.plate.objects
            if any(checks.open_edges(item.triangles))
        ])

    def repair_items(self, items: list[scene.PlateObject]) -> None:
        if not items or self.working or self.slicer.busy:
            return
        self.set_painting(False)
        # Repair changes an object in place, so it is given a copy.
        jobs = [(item, item.triangles, item.paint, replace(item)) for item in items]

        def work() -> list:
            return [repair.repair_object(copy) for *_, copy in jobs]

        def done(reports: list[repair.Report]) -> None:
            lines, gone, changed = [], 0, 0
            with self.document.editing() as plate:
                for (item, triangles, codes, copy), report in zip(jobs, reports, strict=True):
                    if (item not in plate.objects or item.triangles is not triangles
                            or item.paint is not codes):
                        gone += 1
                        continue
                    lines.append(f"{item.name}: " + "; ".join(report.lines()) + ".")
                    if report.changed:
                        changed += 1
                        item.triangles, item.paint = copy.triangles, copy.paint
                        item.source, item.cuts = copy.source, copy.cuts
                        item._cache = item._adjacency = None
            if gone:
                lines.append("A model changed while it was being repaired and was left alone.")
            if changed:
                lines.append("Undo brings the old shape back.")
            self.say(" ".join(lines))
            if lines:
                self.show_report("Repair", "\n".join(lines))

        size = sum(len(item.triangles) for item in items)
        self._work_on("Repairing", size, work, done)

    def auto_prepare(self) -> None:
        """Repair, turn and arrange every object on the plate, as one undoable step."""
        plate = self.document.plate
        if not plate.objects or self.working or self.slicer.busy:
            return
        self.set_painting(False)
        copy = scene.Plate(plate.bed, [replace(o) for o in plate.objects])
        jobs = [(item, self._pose(item), item.paint, mine)
                for item, mine in zip(plate.objects, copy.objects, strict=True)]
        bed, process = plate.bed, self.process_settings()

        def angle(item: scene.PlateObject) -> float:
            return float(item.settings.get(
                "support_threshold_angle", process.get("support_threshold_angle", 45)
            ) or 0) or 45.0

        def done(outcome: prepare.Outcome) -> None:
            now = self.document.plate
            if now.bed != bed or any(
                item not in now.objects or self._pose(item) != pose or item.paint is not codes
                for item, pose, codes, _ in jobs
            ) or len(now.objects) != len(jobs):
                self.say("The plate changed meanwhile; nothing was moved. Try Auto prepare again.")
                return
            with self.document.editing():
                for item, _, _, mine in jobs:
                    item.triangles, item.paint = mine.triangles, mine.paint
                    item.source, item.cuts = mine.source, mine.cuts
                    item.rotation, item.x, item.y = mine.rotation, mine.x, mine.y
                    item._cache = item._adjacency = None
            self.say(" ".join(outcome.lines()) + " Undo puts everything back.")

        size = sum(len(item.triangles) for item in plate.objects)
        self._work_on(
            "Preparing the plate", size, lambda: prepare.prepare(copy, process, angle), done
        )

    def auto_orient_selected(self) -> None:
        item = self.document.selected
        if not item or self.working or self.slicer.busy:
            return
        self.set_painting(False)
        plate = scene.Plate(
            self.document.plate.bed, [replace(o) for o in self.document.plate.objects]
        )
        copy = plate.objects[self.document.plate.objects.index(item)]
        before, bed = self._pose(item), self.document.plate.bed
        process = self.process_settings()
        angle = float(item.settings.get(
            "support_threshold_angle", process.get("support_threshold_angle", 45)
        ) or 0) or 45.0

        def done(found: orient.Suggestion) -> None:
            if (item not in self.document.plate.objects or self._pose(item) != before
                    or self.document.plate.bed != bed):
                self.say(f"{item.name} changed meanwhile; it was not turned.")
                return
            best, now = found.best, found.current
            if found.blocked:
                self.say(
                    f"{item.name} would print better turned, but there is no room on the plate "
                    "that way. Remove or move other objects and try again."
                )
                return
            if not found.better:
                self.say(
                    f"{item.name} already stands well: about {now.overhang_area:.0f} mm² would "
                    f"need support and {now.contact_area:.0f} mm² rests on the bed."
                )
                return
            with self.document.editing():
                item.rotation, item.x, item.y = copy.rotation, copy.x, copy.y
            self.say(
                f"Turned {item.name}: about {best.overhang_area:.0f} mm² needs support (was "
                f"{now.overhang_area:.0f}), {best.contact_area:.0f} mm² rests on the bed (was "
                f"{now.contact_area:.0f}), {best.height:.0f} mm tall. An estimate from the "
                "shape; check the preview. Undo turns it back."
            )

        self._work_on("Finding the best side", len(item.triangles),
                      lambda: orient.auto_orient(plate, copy, angle), done)

    @staticmethod
    def _pose(item: scene.PlateObject) -> tuple:
        return (id(item.triangles), item.x, item.y, item.rotation, item.scale, item.mirrored)

    def _work_on(
        self, what: str, triangles: int, work: Callable[[], object], done: Callable
    ) -> None:
        """Run work, on a thread for a big model, and hand its outcome to done."""

        def finished(value: object) -> None:
            self.working = ""
            done(value)
            self.update_actions()

        def failed(error: Exception) -> None:
            self.working = ""
            self.update_actions()
            if isinstance(error, (mesh.MeshError, OSError)):
                self.say_error(f"{what} failed: {error}")
            else:
                self.say(f"{what} failed: {error}")

        self.working = what
        self.say(f"{what}…")
        self.update_actions()
        if triangles >= BIG:
            self.workers.run(work, finished, failed)
            return
        try:
            value = work()
        except Exception as error:  # reported the same way as from a thread
            failed(error)
        else:
            finished(value)

    def show_report(self, title: str, text: str) -> None:
        QMessageBox.information(self, title, text)
