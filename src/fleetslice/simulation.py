"""Playing sliced G-code back in time, and simplified 3D models of the printers that print it.

The timing is each line's length over its commanded speed, stretched to the slicer's total.
The printer models (see printer_models) move the way the real machines do.
Coordinates are mm, with the bed's corner at x = y = 0 and the nozzle working at z = 0.
"""

from dataclasses import dataclass

import numpy as np

from fleetslice import gcode, printer_models

Colour = tuple[float, float, float]
@dataclass(frozen=True)
class Timeline:
    """When each printed line of some Toolpaths starts and ends, in seconds."""

    paths: gcode.Toolpaths
    ends: np.ndarray  # time at which each segment is finished

    @property
    def total(self) -> float:
        return float(self.ends[-1]) if len(self.ends) else 0.0

    def at(self, seconds: float) -> "Moment":
        count = len(self.ends)
        if not count:
            return Moment(0, np.zeros(3), 0, 0)
        seconds = min(max(seconds, 0.0), self.total)
        index = min(int(np.searchsorted(self.ends, seconds, side="right")), count - 1)
        start = float(self.ends[index - 1]) if index else 0.0
        length = float(self.ends[index]) - start
        part = min(max((seconds - start) / length, 0.0), 1.0) if length > 0 else 1.0
        a, b = self.paths.points[2 * index], self.paths.points[2 * index + 1]
        done = count if seconds >= self.total else index
        layer = int(np.searchsorted(self.paths.layer_ends, index, side="right")) + 1
        return Moment(done, a + (b - a) * part, int(self.paths.tools[index]),
                      min(layer, len(self.paths.layer_ends)))


@dataclass(frozen=True)
class Moment:
    done: int  # segments completely printed
    nozzle: np.ndarray  # x, y, z of the nozzle tip
    tool: int  # counting from 0
    layer: int  # counting from 1


def timeline(paths: gcode.Toolpaths) -> Timeline:
    lines = paths.points.reshape(-1, 2, 3)
    length = np.linalg.norm(lines[:, 1] - lines[:, 0], axis=1).astype(np.float64)
    seconds = length / np.maximum(paths.speeds.astype(np.float64), 1.0)
    ends = np.cumsum(seconds)
    if len(ends) and ends[-1] > 0 and paths.time_seconds:
        ends *= paths.time_seconds / ends[-1]
    return Timeline(paths, ends)


@dataclass(frozen=True)
class Box:
    low: Colour
    size: Colour
    colour: Colour
    group: str  # which moving assembly it belongs to


@dataclass(frozen=True)
class Machine:
    model: str
    width: float
    depth: float
    height: float
    motion: str  # "toolchanger", "bedslinger" or "corexy"
    heads: int = 1

    def offsets(self, x: float, y: float, z: float) -> dict[str, Colour]:
        """How far each assembly has moved when the nozzle is at x, y, z of the print."""
        if self.motion == "bedslinger":  # the bed goes front to back, the arm goes up
            middle = self.depth / 2
            bed = (0.0, middle - y, 0.0)
            return {"static": (0, 0, 0), "bed": bed, "gantry": (0, 0, z), "head": (x, 0, z)}
        # CoreXY: the head moves across a fixed gantry height and the bed goes down.
        return {"static": (0, 0, 0), "bed": (0.0, 0.0, -z), "gantry": (0, y, 0),
                "head": (x, y, 0)}

    def parts(self, colours: list[Colour]) -> list[printer_models.Part]:
        """Every part, placed as it is with the nozzle at x = y = z = 0."""
        if self.motion == "bedslinger":
            posts = 1 if "mini" in self.model else 2
            return printer_models.bedslinger(self.width, self.depth, self.height, colours[0],
                                             posts)
        shell = printer_models.WHITE if self.motion == "toolchanger" else printer_models.GRAPHITE
        return printer_models.enclosed(self.width, self.depth, self.height, self.heads, colours,
                                       shell)

    def hoses(self, nozzle: Colour, tool: int) -> list:
        """The tube or cable to the head, for a nozzle at this point of the print."""
        x, y, z = nozzle
        if self.motion == "bedslinger":
            head = (x, self.depth / 2, z)
        else:
            head = (x, y, 0.0)
        return printer_models.hoses(self.motion, self.width, self.depth, self.height, head,
                                    min(tool, self.heads - 1), self.heads)


_MACHINES = {
    "snapmaker u1": Machine("Snapmaker U1", 270, 270, 270, "toolchanger", 4),
    "bambu lab a1 mini": Machine("Bambu Lab A1 mini", 180, 180, 180, "bedslinger"),
    "bambu lab a1": Machine("Bambu Lab A1", 256, 256, 256, "bedslinger"),
    "bambu lab p1s": Machine("Bambu Lab P1S", 256, 256, 256, "corexy"),
    "bambu lab p2s": Machine("Bambu Lab P2S", 256, 256, 256, "corexy"),
}
MODELS = tuple(machine.model for machine in _MACHINES.values())


def machine_for(model: str | None) -> Machine:
    """The model named, also from a profile name such as "Snapmaker U1 (0.4 nozzle)"."""
    name = (model or "").lower()
    # Longest first, so that "A1 mini" is not taken for an "A1".
    for key in sorted(_MACHINES, key=len, reverse=True):
        if name.startswith(key):
            return _MACHINES[key]
    return Machine(model or "Other printer", 250, 250, 250, "corexy")
