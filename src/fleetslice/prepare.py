"""Get a whole plate ready in one go: repair open meshes, turn every object, then arrange.

Worked out on a copy of the plate; the caller applies the result as one undoable step.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import numpy as np

from fleetslice import checks, orient, repair, scene


@dataclass
class Outcome:
    repaired: list[str] = field(default_factory=list)  # objects whose mesh was changed
    turned: list[str] = field(default_factory=list)  # objects put on a better side
    no_room: list[str] = field(default_factory=list)  # objects that did not fit on the plate
    kept_as_placed: bool = False  # turning was dropped because the objects then did not fit

    def lines(self) -> list[str]:
        parts = []
        if self.repaired:
            parts.append(f"repaired {len(self.repaired)}")
        if self.turned:
            parts.append(f"turned {len(self.turned)}")
        parts.append("arranged")
        text = "Auto prepare: " + ", ".join(parts) + "."
        out = [text]
        if self.kept_as_placed:
            out.append("Turning them left no room for everything, so they keep their own sides.")
        if self.no_room:
            out.append("No room for: " + ", ".join(self.no_room)
                       + ". Scale them down, or remove some and print them next.")
        return out


def prepare(
    plate: scene.Plate, process: Mapping, angle_for: Callable[[scene.PlateObject], float]
) -> Outcome:
    """Repair, turn and arrange the objects of plate, in place (give it a copy)."""
    outcome = Outcome()
    for item in plate.objects:
        if any(checks.open_edges(item.triangles)) and repair.repair_object(item).changed:
            outcome.repaired.append(item.name)
    before = {id(item): item.rotation for item in plate.objects}
    for item in plate.objects:
        found = orient.suggest(item, angle_for(item), plate.bed.height)
        if found.better:
            item.lay_flat(np.array(found.best.down))
            outcome.turned.append(item.name)
    left = plate.arrange(process=process)
    if left and outcome.turned:
        for item in plate.objects:
            item.rotation = before[id(item)]
        outcome.turned, outcome.kept_as_placed = [], True
        left = plate.arrange(process=process)
    outcome.no_room = [item.name for item in left]
    return outcome
