"""Read sliced G-code back for the layer preview."""

import math
import re
from array import array
from dataclasses import dataclass, field

import numpy as np

ARC_STEP = math.radians(10)
_DURATION = re.compile(r"(\d+)\s*([dhms])")
_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_TIME = "; estimated printing time (normal mode) = "
_GRAMS = "; filament used [g] = "
_COLOURS = "; filament_colour = "
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
_WIDTH = 0.42  # mm, where the file does not say
_BAMBU_TIME = "total estimated time: "
_MAX_TOOL = 15  # Bambu Lab G-code also sends T255, T1000 and the like, which are not filaments
# For Bambu Lab printers the engine words these comments differently.
_BAMBU_COMMENTS = {
    "; CHANGE_LAYER": ";LAYER_CHANGE",
    "; FEATURE: ": ";TYPE:",
    "; Z_HEIGHT: ": ";Z:",
    "; LAYER_HEIGHT: ": ";HEIGHT:",
    "; LINE_WIDTH: ": ";WIDTH:",
}


def _empty(dtype) -> np.ndarray:
    return field(default_factory=lambda: np.empty(0, dtype))


@dataclass(frozen=True)
class Toolpaths:
    """Printed lines in print order. Segment arrays are aligned with `kinds`."""

    points: np.ndarray  # (segments * 2, 3): start and end of each printed line
    kinds: list[str]  # one feature name per segment
    layer_ends: list[int]  # segments printed up to the end of each layer
    time: str | None
    grams: float | None
    speeds: np.ndarray = _empty(np.float32)  # commanded mm/s per segment
    tools: np.ndarray = _empty(np.uint8)  # toolhead per segment, counting from 0
    layer_z: np.ndarray = _empty(np.float32)  # print height of each layer, mm
    layer_heights: np.ndarray = _empty(np.float32)  # thickness of each layer, mm
    layer_times: np.ndarray | None = None  # estimated seconds per layer
    time_seconds: int | None = None
    tool_grams: tuple[float, ...] = ()  # one per toolhead
    tool_changes: int = 0
    widths: np.ndarray = _empty(np.float32)  # mm per segment
    colours: tuple[str, ...] = ()  # filament colours the file was sliced with

    def heights(self) -> np.ndarray:
        """Layer thickness under each segment, mm."""
        counts = np.diff(np.array(self.layer_ends, np.intp), prepend=0)
        return np.repeat(self.layer_heights, counts)

    def segment_range(self, first: int, last: int | None = None) -> tuple[int, int]:
        """Segments of layers first..last (from 1, inclusive); one layer if last is None.

        The matching points are `points[2 * start : 2 * end]`.
        """
        if not self.layer_ends:
            return 0, 0
        count = len(self.layer_ends)
        first = min(max(first, 1), count)
        last = first if last is None else min(max(last, first), count)
        return self.layer_ends[first - 2] if first > 1 else 0, self.layer_ends[last - 1]

    def categories(self, by: str) -> tuple[list[str], np.ndarray]:
        """Labels and one label index per segment, for `by` "feature" or "tool"."""
        if by == "tool":
            used, codes = np.unique(self.tools, return_inverse=True)
            return [f"Toolhead {tool + 1}" for tool in used], codes
        if by == "feature":
            index = {name: number for number, name in enumerate(dict.fromkeys(self.kinds))}
            codes = np.fromiter(map(index.__getitem__, self.kinds), np.intp, len(self.kinds))
            return list(index), codes
        raise ValueError(f"unknown category: {by}")


def parse_duration(text: str) -> int | None:
    """Seconds in Orca's "1d 2h 3m 4s" form."""
    parts = _DURATION.findall(text)
    return sum(int(number) * _SECONDS[unit] for number, unit in parts) if parts else None


def parse(text: str) -> Toolpaths:
    """Collect extruding moves from Orca G-code (relative extrusion, XY-plane arcs).

    Layer times are commanded distance over speed, without acceleration or heating
    waits, scaled so they add up to the slicer's own total.
    """
    points = array("f")
    speeds = array("f")
    widths = array("f")
    width = _WIDTH
    colours: tuple[str, ...] = ()
    tools = array("B")
    kinds: list[str] = []
    layer_ends: list[int] = []
    layer_z: list[float] = []
    layer_heights: list[float] = []
    durations: list[float] = []
    x = y = z = 0.0
    feed = 0.0  # mm/min
    tool = changes = 0
    duration = 0.0
    kind = "Other"
    time = grams = None
    relative = False  # G91, used by toolchange z-hops
    started = False  # skips the purge line drawn before the first layer

    def end_layer() -> None:
        layer_ends.append(len(kinds))
        durations.append(duration)

    for line in text.splitlines():
        if not line:
            continue
        head = line[0]
        if head == ";":
            if line.startswith("; "):
                for theirs, ours in _BAMBU_COMMENTS.items():
                    if line.startswith(theirs):
                        line = ours + line[len(theirs) :]
                        break
                else:
                    if _BAMBU_TIME in line and time is None:
                        time = line.split(_BAMBU_TIME)[1].split(";")[0].strip()
            if line.startswith(";TYPE:"):
                kind = line[6:].strip()
            elif line.startswith(";WIDTH:"):
                width = float(line[7:])
            elif line.startswith(_COLOURS):
                values = (v.strip().strip('"') for v in line[len(_COLOURS) :].split(";"))
                colours = tuple(v[:7] if _COLOUR.match(v) else "#808080" for v in values)
            elif line.startswith(";LAYER_CHANGE"):
                if started:
                    end_layer()
                started = True
                duration = 0.0
                layer_z.append(math.nan)
                layer_heights.append(math.nan)
            elif started and line.startswith(";Z:"):
                layer_z[-1] = float(line[3:])
            elif started and line.startswith(";HEIGHT:") and math.isnan(layer_heights[-1]):
                layer_heights[-1] = float(line[8:])
            elif line.startswith(_TIME):
                time = line[len(_TIME) :].strip()
            elif line.startswith(_GRAMS):
                grams = tuple(float(value) for value in line[len(_GRAMS) :].split(","))
            continue
        if head == "T":
            number = line[1:].split(";")[0].strip()
            if number.isdigit() and int(number) <= _MAX_TOOL and int(number) != tool:
                tool = int(number)
                changes += started
            continue
        if head != "G":
            continue
        words = line.partition(";")[0].split()  # a comment may follow with no space
        command = words[0]
        if command == "G90" or command == "G91":
            relative = command == "G91"
            continue
        if command not in ("G1", "G0", "G2", "G3"):
            continue
        end_x, end_y, end_z = x, y, z
        i = j = e = 0.0
        moved = False
        for word in words[1:]:
            letter = word[0]
            if letter == "X":
                end_x = x + float(word[1:]) if relative else float(word[1:])
                moved = True
            elif letter == "Y":
                end_y = y + float(word[1:]) if relative else float(word[1:])
                moved = True
            elif letter == "E":
                e = float(word[1:])
            elif letter == "F":
                feed = float(word[1:])
            elif letter == "Z":
                end_z = z + float(word[1:]) if relative else float(word[1:])
            elif letter == "I":
                i = float(word[1:])
                moved = True
            elif letter == "J":
                j = float(word[1:])
                moved = True
        length = 0.0
        if moved:
            if command == "G2" or command == "G3":
                path = _arc(x, y, end_x, end_y, i, j, clockwise=command == "G2")
            else:
                path = ((x, y), (end_x, end_y))
            ax, ay = x, y
            for bx, by in path[1:]:
                length += math.hypot(bx - ax, by - ay)
                if started and e > 0:
                    points.extend((ax, ay, end_z, bx, by, end_z))
                    kinds.append(kind)
                    speeds.append(feed / 60)
                    widths.append(width)
                    tools.append(tool)
                ax, ay = bx, by
        if feed > 0:
            duration += (length or abs(end_z - z) or abs(e)) * 60 / feed
        x, y, z = end_x, end_y, end_z
    if started:
        end_layer()

    heights_z = np.array(layer_z, np.float32)
    for index in np.flatnonzero(np.isnan(heights_z)):
        # No ;Z: comment: take the height of the layer's last printed line.
        end = layer_ends[index]
        heights_z[index] = points[6 * end - 1] if end else 0.0
    thickness = np.array(layer_heights, np.float32)
    missing = np.isnan(thickness)
    thickness[missing] = np.diff(heights_z, prepend=np.float32(0))[missing]

    seconds = parse_duration(time) if time else None
    layer_times = None
    if seconds and sum(durations) > 0:
        layer_times = np.array(durations) * (seconds / sum(durations))
    return Toolpaths(
        points=np.frombuffer(points, np.float32).reshape(-1, 3),
        kinds=kinds,
        layer_ends=layer_ends,
        time=time,
        grams=sum(grams) if grams else None,
        speeds=np.frombuffer(speeds, np.float32),
        tools=np.frombuffer(tools, np.uint8),
        layer_z=heights_z,
        layer_heights=thickness,
        layer_times=layer_times,
        time_seconds=seconds,
        tool_grams=grams or (),
        tool_changes=changes,
        widths=np.frombuffer(widths, np.float32),
        colours=colours,
    )


def _arc(x, y, end_x, end_y, i, j, *, clockwise):
    centre_x, centre_y = x + i, y + j
    radius = math.hypot(i, j)
    start = math.atan2(y - centre_y, x - centre_x)
    sweep = math.atan2(end_y - centre_y, end_x - centre_x) - start
    # Equal start and end points mean a full circle.
    if clockwise and sweep >= 0:
        sweep -= math.tau
    elif not clockwise and sweep <= 0:
        sweep += math.tau
    steps = max(1, math.ceil(abs(sweep) / ARC_STEP))
    middle = [
        (
            centre_x + radius * math.cos(start + sweep * step / steps),
            centre_y + radius * math.sin(start + sweep * step / steps),
        )
        for step in range(1, steps)
    ]
    return [(x, y), *middle, (end_x, end_y)]
