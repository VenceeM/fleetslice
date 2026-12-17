"""Colours for the toolpath preview."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from printbridge import gcode
from printbridge.gui import theme

MODES = {"feature": "Feature", "tool": "Toolhead", "speed": "Speed"}


@dataclass(frozen=True)
class Colouring:
    labels: list[str]
    swatches: list[str]  # one colour per label
    codes: np.ndarray  # label index of each segment; empty for speed
    segments: np.ndarray  # (segments, 4) RGBA
    speed_range: tuple[float, float] | None = None


def _rgb(colour: str) -> tuple[float, float, float]:
    return tuple(int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))


def colour(paths: gcode.Toolpaths, mode: str, filaments: Sequence[str]) -> Colouring:
    count = len(paths.kinds)
    segments = np.ones((count, 4), np.float32)
    if mode == "speed":
        low = float(paths.speeds.min()) if count else 0.0
        high = float(paths.speeds.max()) if count else 0.0
        where = (paths.speeds - low) / max(high - low, 1e-9)
        stops = np.linspace(0, 1, len(theme.SPEED_RAMP))
        ramp = np.array([_rgb(c) for c in theme.SPEED_RAMP])
        for channel in range(3):
            segments[:, channel] = np.interp(where, stops, ramp[:, channel])
        return Colouring([], [], np.empty(0, np.intp), segments, (low, high))
    labels, codes = paths.categories(mode)
    if mode == "tool":
        heads = np.unique(paths.tools)
        swatches = [filaments[head % len(filaments)] for head in heads]
    else:
        swatches = [theme.FEATURES.get(name, theme.OTHER_FEATURE) for name in labels]
    if count:
        segments[:, :3] = np.array([_rgb(c) for c in swatches], np.float32)[codes]
    return Colouring(labels, swatches, codes, segments)


def visible(colouring: Colouring, hidden: set[str], start: int, end: int) -> np.ndarray:
    """Indices of the segments in start..end whose label is not hidden."""
    indices = np.arange(start, end)
    if hidden and len(colouring.codes):
        shown = np.array([label not in hidden for label in colouring.labels])
        indices = indices[shown[colouring.codes[start:end]]]
    return indices
