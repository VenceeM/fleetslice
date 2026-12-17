"""Choose which way up to print a model: little overhang to support, much contact with the bed.

It is a geometric estimate, not a slice: bridges and strength are not considered.
"""

import math
from dataclasses import dataclass

import numpy as np

from fleetslice import scene

_CONTACT = 0.05  # mm above the bed that still counts as touching it
_CANDIDATES = 60


@dataclass(frozen=True)
class Orientation:
    down: tuple[float, float, float]  # the direction, of the object as placed, to put down
    overhang_area: float  # mm² needing support
    contact_area: float  # mm² flat on the bed
    height: float  # mm
    score: float  # lower is better


@dataclass(frozen=True)
class Suggestion:
    best: Orientation
    current: Orientation
    blocked: bool = False  # a better side exists, but there is no room to stand it so

    @property
    def better(self) -> bool:
        """Whether turning the object is worth it."""
        return self.best.score < self.current.score - max(1.0, 0.02 * abs(self.current.score))


def _rate(
    down: np.ndarray, triangles: np.ndarray, normals: np.ndarray, areas: np.ndarray, cosine: float
) -> Orientation:
    heights = -(triangles @ down)
    heights -= heights.min()
    resting = heights.max(axis=1) <= _CONTACT
    facing = normals @ down
    hanging = (facing > cosine) & ~resting
    contact = float(areas[resting & (facing > 0.99)].sum())
    overhang = float(areas[hanging].sum())
    # Roughly the volume of support: its footprint times how high it has to reach.
    volume = float((areas[hanging] * facing[hanging] * heights[hanging].mean(axis=1)).sum())
    height = float(heights.max())
    score = overhang + volume / 20 - contact / 2 + height / 10
    if contact < 1.0:
        score += 0.1 * float(areas.sum())  # balanced on a point or an edge
    return Orientation(tuple(down.tolist()), overhang, contact, height, score)


def suggest(
    item: scene.PlateObject, overhang_angle: float = 45.0, max_height: float = math.inf
) -> Suggestion:
    """Compare the ways the object could stand with the way it stands now.

    overhang_angle is in degrees from horizontal: flatter undersides need support.
    """
    triangles = item.placed().astype(np.float64)
    triangles -= triangles.mean(axis=(0, 1))
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    length = np.linalg.norm(cross, axis=1)
    solid = length > 1e-10
    triangles, areas = triangles[solid], length[solid] / 2
    normals = cross[solid] / length[solid, None]
    # The directions most of the surface faces, then the axes.
    keys, index = np.unique(normals.round(2), axis=0, return_inverse=True)
    weight = np.bincount(index.ravel(), areas)
    common = []
    for key in np.argsort(-weight)[:_CANDIDATES]:
        total = (normals[index.ravel() == key] * areas[index.ravel() == key, None]).sum(axis=0)
        size = np.linalg.norm(total)
        common.append(total / size if size > 1e-9 else keys[key] / np.linalg.norm(keys[key]))
    candidates = [*common, *np.eye(3), *-np.eye(3)]
    cosine = math.cos(math.radians(overhang_angle))
    rated = [_rate(down, triangles, normals, areas, cosine) for down in candidates]
    current = _rate(np.array([0.0, 0.0, -1.0]), triangles, normals, areas, cosine)
    rated = [found for found in rated if found.height <= max_height]
    return Suggestion(min([current, *rated], key=lambda found: found.score), current)


def auto_orient(
    plate: scene.Plate, item: scene.PlateObject, overhang_angle: float = 45.0
) -> Suggestion:
    """Turn the object the best way if that is worth it, and keep it clear of the others."""
    def fits() -> bool:
        alone = scene.Plate(plate.bed, [item])
        others = [o.outline() for o in plate.objects if o is not item]
        return not alone.problems() and not any(
            scene._collide(item.outline(), other) for other in others
        )

    found = suggest(item, overhang_angle, plate.bed.height)
    if found.better:
        before = item.rotation, item.x, item.y
        fitted = fits()
        item.lay_flat(np.array(found.best.down))
        plate.settle(item)
        if fitted and not fits():  # never trade a printable plate for a better side
            item.rotation, item.x, item.y = before
            return Suggestion(found.current, found.current, blocked=True)
    return found
