"""Temperature tower: a test model, and G-code that changes temperature by height.

Use: slice the file from `write_tower(path, len(temperatures))` with one toolhead, then pass
the G-code through `set_temperatures` before exporting it.
"""

import re
from collections.abc import Sequence
from pathlib import Path

import numpy as np

LEVEL_HEIGHT = 10.0  # mm per temperature
_COLUMNS = (0.0, 8.0, 33.0, 41.0)  # two 8 mm posts with a 25 mm bridge between
_DEPTH = 8.0
COOLEST, HOTTEST = 150, 300  # °C; the U1's hot ends are rated to 300
_BRIDGE = 1.0  # thickness of the slab closing each level
_HEATER = re.compile(r"^(M10[49]\b[^;]*?\bS)(\d+)(.*)$")


class CalibrationError(Exception):
    """The G-code does not match the temperature tower."""


def temperatures(start: int, stop: int, step: int = 5) -> list[int]:
    """Temperatures from the bottom of the tower upwards, including both ends."""
    if step <= 0:
        raise ValueError("step must be positive")
    return list(range(start, stop + (1 if stop >= start else -1), step if stop >= start else -step))


def tower(levels: int, level_height: float = LEVEL_HEIGHT) -> np.ndarray:
    """A closed mesh with one bridge per level, shaped (faces, 3, 3), in mm."""
    heights = [0.0]
    for level in range(levels):
        heights += [(level + 1) * level_height - _BRIDGE, (level + 1) * level_height]
    rows = len(heights) - 1

    def solid(column: int, row: int) -> bool:
        # Odd rows are the bridge slabs; even rows leave the middle open.
        return 0 <= column < 3 and 0 <= row < rows and (column != 1 or row % 2 == 1)

    faces = []

    def quad(a, b, c, d) -> None:
        faces.extend([(a, b, c), (a, c, d)])

    for column in range(3):
        for row in range(rows):
            if not solid(column, row):
                continue
            x0, x1 = _COLUMNS[column], _COLUMNS[column + 1]
            z0, z1 = heights[row], heights[row + 1]
            y0, y1 = 0.0, _DEPTH
            quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))  # front
            quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))  # back
            if not solid(column - 1, row):
                quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))
            if not solid(column + 1, row):
                quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))
            if not solid(column, row - 1):
                quad((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))
            if not solid(column, row + 1):
                quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))
    return np.array(faces, np.float32)


def write_tower(path: Path, levels: int, level_height: float = LEVEL_HEIGHT) -> None:
    """Save the tower as an ASCII STL.

    Not binary: Orca guesses the format from high bytes near the start of the file,
    finds none in these small round coordinates, and fails to load it.
    """
    lines = ["solid tower"]
    for face in tower(levels, level_height):
        lines += ["facet normal 0 0 0", "outer loop"]
        lines += [f"vertex {x:g} {y:g} {z:g}" for x, y, z in face.tolist()]
        lines += ["endloop", "endfacet"]
    path.write_text("\n".join([*lines, "endsolid tower", ""]), encoding="ascii")


def set_temperatures(
    text: str, values: Sequence[int], level_height: float = LEVEL_HEIGHT
) -> str:
    """Give each level of a sliced tower its own nozzle temperature.

    Every heating command from the first layer on is rewritten to the level's value.
    Raises CalibrationError if the G-code is not this tower printed with one toolhead.
    """
    if not values or not all(COOLEST <= value <= HOTTEST for value in values):
        raise CalibrationError(f"temperatures must be between {COOLEST} and {HOTTEST} °C")
    output: list[str] = []
    tool = "0"
    level = -1
    in_layers = pending = False
    top = 0.0
    height = 0.0
    z = 0.0
    for line in text.splitlines():
        if line.startswith("T") and line[1:].split(";")[0].strip().isdigit():
            chosen = line[1:].split(";")[0].strip()
            if in_layers and chosen != tool:
                raise CalibrationError("the tower must be printed with one toolhead")
            tool = chosen
        elif line.startswith(";LAYER_CHANGE"):
            in_layers = pending = True
        elif in_layers and line.startswith(";Z:"):
            z = top = float(line[3:])
        elif in_layers and pending and line.startswith(";HEIGHT:"):
            height = float(line[8:])
            pending = False
            output.append(line)
            wanted = int((z - height / 2) // level_height)
            wanted = min(max(wanted, 0), len(values) - 1)
            if wanted != level:
                # Wait before the first layer; later changes happen while printing.
                command = "M109" if level < 0 else "M104"
                level = wanted
                output.append(f"{command} S{values[level]} T{tool} ; temperature tower")
            continue
        elif in_layers and level >= 0 and (match := _HEATER.match(line)):
            # Leave cool-downs and the end of the print alone.
            if int(match[2]) >= COOLEST:
                line = f"{match[1]}{values[level]}{match[3]}"
        output.append(line)
    expected = len(values) * level_height
    if level < 0 or abs(top - expected) > 0.5:
        raise CalibrationError(
            f"the G-code is {top:.1f} mm tall, but the tower should be {expected:.1f} mm"
        )
    return "\n".join(output) + "\n"
