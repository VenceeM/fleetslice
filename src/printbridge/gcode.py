"""Read sliced G-code back for the layer preview."""

import math
import re
from dataclasses import dataclass

import numpy as np

ARC_STEP = math.radians(10)
_WORD = re.compile(r"([XYZEIJ])(-?\d*\.?\d+)")


@dataclass(frozen=True)
class Toolpaths:
    points: np.ndarray  # (segments * 2, 3): start and end of each printed line
    kinds: list[str]  # one feature name per segment
    layer_ends: list[int]  # segments printed up to the end of each layer
    time: str | None
    grams: float | None


def parse(text: str) -> Toolpaths:
    """Collect extruding moves from Orca G-code (relative extrusion, XY-plane arcs)."""
    points: list[tuple[float, float, float]] = []
    kinds: list[str] = []
    layer_ends: list[int] = []
    x = y = z = 0.0
    kind = "Other"
    started = False  # skips the purge line drawn before the first layer
    for line in text.splitlines():
        if line.startswith(";"):
            if line.startswith(";LAYER_CHANGE"):
                if started:
                    layer_ends.append(len(kinds))
                started = True
            elif line.startswith(";TYPE:"):
                kind = line[6:].strip()
            continue
        command = line.split(" ", 1)[0]
        if command not in ("G0", "G1", "G2", "G3"):
            continue
        words = {letter: float(value) for letter, value in _WORD.findall(line.split(";")[0])}
        end_x, end_y = words.get("X", x), words.get("Y", y)
        z = words.get("Z", z)
        moved = "X" in words or "Y" in words or "I" in words or "J" in words
        if started and moved and words.get("E", 0) > 0:
            path = [(x, y), (end_x, end_y)]
            if command in ("G2", "G3"):
                path = _arc(x, y, end_x, end_y, words, clockwise=command == "G2")
            for (ax, ay), (bx, by) in zip(path, path[1:], strict=False):
                points.extend([(ax, ay, z), (bx, by, z)])
                kinds.append(kind)
        x, y = end_x, end_y
    if started:
        layer_ends.append(len(kinds))

    time = re.search(r"^; estimated printing time \(normal mode\) = (.+)$", text, re.M)
    grams = re.search(r"^; filament used \[g\] = (.+)$", text, re.M)
    return Toolpaths(
        points=np.array(points, np.float32).reshape(-1, 3),
        kinds=kinds,
        layer_ends=layer_ends,
        time=time.group(1) if time else None,
        grams=sum(float(value) for value in grams.group(1).split(",")) if grams else None,
    )


def _arc(x, y, end_x, end_y, words, *, clockwise):
    centre_x, centre_y = x + words.get("I", 0), y + words.get("J", 0)
    radius = math.hypot(x - centre_x, y - centre_y)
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
            centre_x + radius * math.cos(start + sweep * i / steps),
            centre_y + radius * math.sin(start + sweep * i / steps),
        )
        for i in range(1, steps)
    ]
    return [(x, y), *middle, (end_x, end_y)]
