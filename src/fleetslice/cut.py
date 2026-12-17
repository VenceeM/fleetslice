"""Cut a model at a plane into two closed parts.

A cut is made in the object's own frame as placed: centred on x and y, resting on z=0. It is
remembered as a Step, so that a project can repeat it on the model file.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from fleetslice import checks, paint, scene

BOTH, LOW, HIGH = "both", "low", "high"
NAMES = (("left", "right"), ("front", "back"), ("bottom", "top"))  # per axis: low, high
MAX_STEPS = 32
_CLEARANCE = 5e-4  # mm between the plane and any vertex, so no triangle lies along the cut
_NUDGE = 1.3e-3
_GAP = 5.0  # mm left between side by side parts


class CutError(Exception):
    """The model cannot be cut there."""


@dataclass(frozen=True)
class Step:
    """One cut: how the object was turned and sized, the plane, and which side was kept."""

    rotation: tuple[float, float, float]
    scale: tuple[float, float, float]
    mirrored: tuple[bool, bool, bool]
    axis: int
    offset: float
    high: bool

    @classmethod
    def from_data(cls, data: dict) -> Step:
        """Raises ValueError, TypeError or KeyError for damaged data."""
        step = cls(
            tuple(float(v) for v in data["rotation"]),
            tuple(float(v) for v in data["scale"]),
            tuple(bool(v) for v in data["mirrored"]),
            int(data["axis"]),
            float(data["offset"]),
            bool(data["high"]),
        )
        numbers = [*step.rotation, *step.scale, step.offset]
        if not (
            len(step.rotation) == len(step.scale) == len(step.mirrored) == 3
            and step.axis in (0, 1, 2)
            and all(math.isfinite(v) and abs(v) <= 1e5 for v in numbers)
            and min(step.scale) > 0
        ):
            raise ValueError("cut")
        return step


def split(triangles: np.ndarray, axis: int, offset: float) -> tuple:
    """Cut a mesh shaped (faces, 3, 3) where coordinate `axis` equals offset.

    Returns ((low, source), (high, source)): each part's triangles, capped, and for each
    triangle the face it is an unchanged or partial copy of (-1 for the cap). Raises CutError.
    """
    points = np.asarray(triangles, np.float64)
    vertices, index = np.unique(
        np.round(points.reshape(-1, 3), 4) + 0.0, axis=0, return_inverse=True
    )
    faces = index.reshape(-1, 3)
    origin = np.flatnonzero(
        (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    )
    faces = faces[origin]
    if not len(faces):
        raise CutError("the model has no surface")
    corners = vertices[faces] - vertices.mean(axis=0)
    if np.einsum("ij,ij->", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])) < 0:
        faces = faces[:, ::-1]  # wound inside out

    coordinate = vertices[:, axis]
    offset = _clear_of_vertices(coordinate, offset)
    above = coordinate > offset
    if above.all() or not above.any():
        raise CutError("the cut does not pass through the model")

    sides = above[faces]
    crossing = np.flatnonzero((sides.any(axis=1)) & ~(sides.all(axis=1)))
    new: list[np.ndarray] = []
    made: dict[tuple[int, int], int] = {}

    def meet(a: int, b: int) -> int:
        """The point where edge a-b crosses the plane, the same for both its triangles."""
        key = (a, b) if a < b else (b, a)
        if key not in made:
            first, second = vertices[key[0]], vertices[key[1]]
            along = (offset - first[axis]) / (second[axis] - first[axis])
            point = first + along * (second - first)
            point[axis] = offset
            made[key] = len(vertices) + len(new)
            new.append(point)
        return made[key]

    parts: tuple[list, list] = ([], [])
    sources: tuple[list, list] = ([], [])
    rim: list[tuple[int, int]] = []  # directed edges of the cap of the low part
    for face in crossing.tolist():
        a, b, c = faces[face].tolist()
        flags = sides[face].tolist()
        # Turn the triangle so that a is the corner alone on its side.
        if flags[0] == flags[2]:
            a, b, c, alone = b, c, a, flags[1]
        elif flags[0] == flags[1]:
            a, b, c, alone = c, a, b, flags[2]
        else:
            alone = flags[0]
        p, q = meet(a, b), meet(a, c)
        parts[alone].append((a, p, q))
        parts[not alone].extend([(p, b, c), (p, c, q)])
        sources[alone].append(face)
        sources[not alone].extend([face, face])
        rim.append((p, q) if alone else (q, p))

    every = np.vstack([vertices, np.array(new).reshape(-1, 3)])
    plane = every[:, [(axis + 1) % 3, (axis + 2) % 3]]
    # Whole numbers make every "which side of this line" test exact.
    unit = max(float(np.ptp(plane, axis=0).max()) / 2**25, 1e-6)
    plane = np.round((plane - plane.min(axis=0)) / unit).astype(np.int64)
    cap = _cap(plane, rim)

    result = []
    closed = checks.open_edges(vertices[faces]) == (0, 0)
    for high in (False, True):
        whole = np.flatnonzero((sides == high).all(axis=1))
        side = np.concatenate([faces[whole], np.array(parts[high], np.int64).reshape(-1, 3)])
        lid = cap[:, ::-1] if high else cap
        mesh = every[np.concatenate([side, lid])].astype(np.float32)
        source = np.r_[
            origin[whole], origin[np.array(sources[high], np.int64)], np.full(len(cap), -1)
        ]
        if closed and checks.open_edges(mesh) != (0, 0):
            raise CutError("the cut surface could not be closed; move the cut a little")
        result.append((mesh, source))
    return tuple(result)


def _clear_of_vertices(coordinate: np.ndarray, offset: float) -> float:
    near = coordinate[np.abs(coordinate - offset) < 0.5]
    for step in range(400):
        moved = offset + _NUDGE * ((step + 1) // 2) * (1 if step % 2 else -1)
        if not len(near) or np.abs(near - moved).min() >= _CLEARANCE:
            return moved
    raise CutError("the mesh is too fine at that height; move the cut a little")


def _cap(plane: np.ndarray, rim: list[tuple[int, int]]) -> np.ndarray:
    """Triangles filling the loops made by the rim edges, anticlockwise outlines facing up."""
    following: dict[int, int] = {}
    entered: set[int] = set()
    for a, b in rim:
        if a in following or b in entered:
            raise CutError("the mesh is not a clean solid where it is cut; repair it first")
        following[a] = b
        entered.add(b)
    if set(following) != entered:
        raise CutError("the mesh is open where it is cut; repair it first")
    loops = []
    while following:
        start, here = following.popitem()
        loop = [start]
        while here != start:
            loop.append(here)
            here = following.pop(here)
        loops.append(loop)

    areas = [_area(plane[loop]) for loop in loops]
    outers = sorted((a, i) for i, a in enumerate(areas) if a > 0)
    holes: dict[int, list[list[int]]] = {i: [] for _, i in outers}
    for i, area in enumerate(areas):
        if area > 0:
            continue
        point = plane[loops[i][0]]
        owner = next(
            (j for a, j in outers if a > -area and _inside(point, plane[loops[j]])), None
        )
        if owner is None:
            raise CutError("the mesh has faces turned the wrong way; repair it first")
        holes[owner].append(loops[i])
    triangles: list[tuple[int, int, int]] = []
    for i, inner in holes.items():
        outline = loops[i]
        inner = sorted(inner, key=lambda h: -plane[h, 0].max())
        for number, hole in enumerate(inner):
            outline = _bridge(plane, outline, hole, inner[number + 1 :])
        triangles += _ears(plane, outline)
    return np.array(triangles, np.int64).reshape(-1, 3)


def _area(points: np.ndarray) -> float:
    x, y = (points - points[0]).astype(np.float64).T
    return float(x @ np.roll(y, -1) - y @ np.roll(x, -1)) / 2


def _inside(point: np.ndarray, polygon: np.ndarray) -> bool:
    start, end = polygon, np.roll(polygon, -1, axis=0)
    spans = (start[:, 1] > point[1]) != (end[:, 1] > point[1])
    start, end = start[spans], end[spans]
    x = start[:, 0] + (point[1] - start[:, 1]) / (end[:, 1] - start[:, 1]) * (
        end[:, 0] - start[:, 0]
    )
    return bool((x > point[0]).sum() % 2)


def _cross(a: np.ndarray, b: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Positive where p is left of the line from a to b. Exact on integer points."""
    return (b[..., 0] - a[..., 0]) * (p[..., 1] - a[..., 1]) - (b[..., 1] - a[..., 1]) * (
        p[..., 0] - a[..., 0]
    )


def _within(before, here, after, target) -> bool:
    """Whether the way from here to target starts inside an anticlockwise outline."""
    left_of_next = _cross(here, after, target) > 0
    left_of_last = _cross(before, here, target) > 0
    if _cross(before, here, after) > 0:
        return bool(left_of_next and left_of_last)
    return bool(left_of_next or left_of_last)


def _blocked(a: np.ndarray, b: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> bool:
    """Whether the segment a-b crosses an edge, or runs through the end of one."""
    one, two = _cross(a, b, starts), _cross(a, b, ends)
    three, four = _cross(starts, ends, a), _cross(starts, ends, b)
    if ((np.sign(one) * np.sign(two) < 0) & (np.sign(three) * np.sign(four) < 0)).any():
        return True
    touching = (
        (one == 0)
        & ((starts >= np.minimum(a, b)) & (starts <= np.maximum(a, b))).all(axis=1)
        & (starts != a).any(axis=1)
        & (starts != b).any(axis=1)
    )
    return bool(touching.any())


def _bridge(
    plane: np.ndarray, outline: list[int], hole: list[int], others: list[list[int]]
) -> list[int]:
    """Join a hole into the outline by a doubled edge to the nearest corner in plain view."""
    first = int(np.argmax(plane[hole, 0]))
    hole = hole[first:] + hole[:first]
    loops = [outline, hole, *others]
    starts = plane[[v for loop in loops for v in loop]]
    ends = plane[[v for loop in loops for v in loop[1:] + loop[:1]]]
    m, last, following = plane[hole[0]], plane[hole[-1]], plane[hole[1]]
    points = plane[outline]
    away = (points - m).astype(np.float64)
    for k in np.argsort(np.hypot(*away.T), kind="stable").tolist():
        corner = points[k]
        if (
            _within(points[k - 1], corner, points[(k + 1) % len(outline)], m)
            and _within(last, m, following, corner)
            and not _blocked(m, corner, starts, ends)
        ):
            return outline[: k + 1] + hole + [hole[0]] + outline[k:]
    raise CutError("the cut outline could not be filled; move the cut a little")


def _ears(plane: np.ndarray, outline: list[int]) -> list[tuple[int, int, int]]:
    """Ear clipping of a simple anticlockwise outline, which may touch itself at bridges."""
    count = len(outline)
    points = plane[outline]
    before = list(range(-1, count - 1))
    before[0] = count - 1
    after = list(range(1, count + 1))
    after[-1] = 0
    alive = np.ones(count, bool)
    triangles = []
    here, left, stuck, strict = 0, count, 0, True
    while left > 3:
        a, b, c = before[here], here, after[here]
        pa, pb, pc = points[a], points[b], points[c]
        turn = _cross(pa, pb, pc)
        ear = turn > 0 if strict else turn >= 0
        if ear:
            low = np.minimum(np.minimum(pa, pb), pc)
            high = np.maximum(np.maximum(pa, pb), pc)
            near = alive & ((points >= low) & (points <= high)).all(axis=1)
            near[[a, b, c]] = False
            found = np.flatnonzero(near)
            if len(found):
                others = points[found]
                same = [(others == corner).all(1) for corner in (pa, pb, pc)]
                apart = ~(same[0] | same[1] | same[2])
                edge = 0 if turn else 1  # a flat ear has nothing but rim
                ear = not (
                    apart
                    & (_cross(pa, pb, others) >= edge)
                    & (_cross(pb, pc, others) >= edge)
                    & (_cross(pc, pa, others) >= edge)
                ).any()
                # A bridge leaves a second vertex on a corner; its edges must not run
                # into the ear either.
                for mask, (at, one, two) in zip(
                    same, ((pa, pb, pc), (pb, pc, pa), (pc, pa, pb)), strict=True
                ):
                    for twin in found[mask].tolist():
                        ends = points[[before[twin], after[twin]]]
                        if ear and ((_cross(at, one, ends) > 0)
                                    & (_cross(at, two, ends) < 0)).any():
                            ear = False
        if ear:
            triangles.append((outline[a], outline[b], outline[c]))
            after[a], before[c] = c, a
            alive[b] = False
            left -= 1
            here, stuck, strict = c, 0, True
            continue
        here, stuck = c, stuck + 1
        if stuck > left:
            if not strict:
                raise CutError("the cut outline could not be filled; move the cut a little")
            strict, stuck = False, 0
    a, b, c = before[here], here, after[here]
    triangles.append((outline[a], outline[b], outline[c]))
    return triangles


def _frame(triangles: np.ndarray, step: Step) -> np.ndarray:
    item = scene.PlateObject(
        "", triangles, rotation=step.rotation, scale=step.scale, mirrored=step.mirrored
    )
    return item.placed()


def replay(triangles: np.ndarray, steps: Sequence[Step]) -> np.ndarray:
    """A model's object after its cuts. Raises CutError."""
    for step in steps:
        triangles = split(_frame(triangles, step), step.axis, step.offset)[step.high][0]
    return triangles


def parts(
    item: scene.PlateObject, axis: int, distance: float, keep: str = BOTH
) -> tuple[list[scene.PlateObject], int]:
    """The objects a cut makes, and how many painted triangles lost their paint.

    distance is measured from the object's lower, left or front side. Raises CutError.
    """
    if len(item.cuts) >= MAX_STEPS:
        raise CutError("this object has been cut too many times")
    size = item.size[axis]
    if not 0 < distance < size:
        raise CutError(f"the cut must be between 0 and {size:.1f} mm")
    offset = distance if axis == 2 else distance - size / 2
    local = _frame(item.triangles, Step(item.rotation, item.scale, item.mirrored, 2, 0, False))
    halves = split(local, axis, offset)
    mirrored = sum(item.mirrored) % 2
    made, lost = [], 0
    wanted = [(False, *halves[0]), (True, *halves[1])]
    for high, triangles, source in wanted:
        if keep == (LOW if high else HIGH):
            continue
        codes = {}
        unique, uses = np.unique(source, return_counts=True)
        cut_faces = set(unique[uses > 1].tolist())
        for new, old in enumerate(source.tolist()):
            code = item.paint.get(old)
            if code is None:
                continue
            if mirrored:
                code = paint.mirrored_code(code)
            # Painting inside a triangle cannot follow it onto its pieces.
            partial = old in cut_faces or not np.allclose(
                np.sort(triangles[new], axis=0), np.sort(local[old], axis=0), atol=1e-3
            )
            if partial and len(code) > 2:
                lost += 1
                continue
            codes[new] = code
        low_corner = triangles.min(axis=(0, 1))
        high_corner = triangles.max(axis=(0, 1))
        middle = (low_corner + high_corner) / 2
        x, y = item.x + float(middle[0]), item.y + float(middle[1])
        if axis == 0:
            x += _GAP / 2 if high else -_GAP / 2
        elif axis == 1:
            y += _GAP / 2 if high else -_GAP / 2
        step = Step(item.rotation, item.scale, item.mirrored, axis, offset, high)
        made.append(replace(
            item, name=f"{item.name} ({NAMES[axis][high]})", triangles=triangles,
            x=x, y=y, rotation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0),
            mirrored=(False, False, False), paint=codes, settings=dict(item.settings),
            cuts=(*item.cuts, step), _cache=None, _adjacency=None,
        ))
    return made, lost
