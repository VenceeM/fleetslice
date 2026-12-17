"""Find and fix common faults in a model: holes, flipped faces, duplicate and empty faces.

Faults that cannot be fixed with confidence (edges shared by more than two faces, open flat
sheets, very large holes) are left as they are and counted in the report.
"""

import hashlib
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from fleetslice import config, mesh, paint, scene

WELD = 1e-4  # mm; corners closer than this are one point
MAX_HOLE = 2000  # edges


@dataclass(frozen=True)
class Report:
    empty_removed: int = 0  # faces with two corners on one point
    duplicates_removed: int = 0
    flipped: int = 0  # faces turned to face outwards
    holes_filled: int = 0
    faces_added: int = 0
    open_edges: int = 0  # left after repair
    shared_edges: int = 0  # edges of more than two faces; not repaired
    shells: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.empty_removed or self.duplicates_removed or self.flipped
                    or self.faces_added)

    @property
    def watertight(self) -> bool:
        return not self.open_edges and not self.shared_edges

    def lines(self) -> list[str]:
        """The report in words."""
        def of(count: int, word: str) -> str:
            return f"{count} {word}{'' if count == 1 else 's'}"

        found = [
            (self.empty_removed, f"{of(self.empty_removed, 'empty face')} removed"),
            (self.duplicates_removed,
             f"{of(self.duplicates_removed, 'duplicate face')} removed"),
            (self.flipped, f"{of(self.flipped, 'face')} turned to point outwards"),
            (self.holes_filled,
             f"{of(self.holes_filled, 'hole')} closed with {of(self.faces_added, 'new face')}"),
            (self.open_edges, f"{of(self.open_edges, 'open edge')} could not be closed"),
            (self.shared_edges, f"{of(self.shared_edges, 'edge')} shared by more than two "
                                "faces (not repaired)"),
        ]
        return [what for count, what in found if count] or ["No faults found"]


@dataclass(frozen=True)
class Repaired:
    triangles: np.ndarray
    paint: dict[int, str]
    report: Report


def _weld(triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unique points and the faces as indices into them."""
    corners = triangles.reshape(-1, 3)
    keys = np.round(corners.astype(np.float64) / WELD).astype(np.int64)
    _, first, index = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    return corners[first].astype(np.float64), index.reshape(-1, 3)


def _edges(faces: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Directed edges, the undirected edge each belongs to, and each edge's face count."""
    directed = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    _, index, counts = np.unique(
        np.sort(directed, axis=1), axis=0, return_inverse=True, return_counts=True
    )
    return directed, index.ravel(), counts


def _shells(faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Which shell each face is in, and whether to flip it to agree with the rest of it."""
    directed, index, counts = _edges(faces)
    order = np.argsort(index, kind="stable")
    starts = np.r_[0, np.cumsum(counts)]
    pairs = order[starts[:-1][counts == 2][:, None] + [0, 1]]
    first, second = pairs[:, 0], pairs[:, 1]
    # Neighbours agree when they run along their shared edge in opposite directions.
    clash = directed[first, 0] == directed[second, 0]
    neighbours: list[list[tuple[int, bool]]] = [[] for _ in range(len(faces))]
    for a, b, differ in zip((first // 3).tolist(), (second // 3).tolist(), clash.tolist(),
                            strict=True):
        neighbours[a].append((b, differ))
        neighbours[b].append((a, differ))
    shell = [-1] * len(faces)
    flip = [False] * len(faces)
    count = 0
    for seed in range(len(faces)):
        if shell[seed] >= 0:
            continue
        shell[seed] = count
        members = [seed]
        for face in members:  # grows while it is walked
            for other, differ in neighbours[face]:
                if shell[other] < 0:
                    shell[other] = count
                    flip[other] = flip[face] != differ
                    members.append(other)
        # Turn as few faces as possible.
        if sum(flip[face] for face in members) * 2 > len(members):
            for face in members:
                flip[face] = not flip[face]
        count += 1
    return np.array(shell), np.array(flip)


def _flip(faces: np.ndarray, which: np.ndarray) -> None:
    faces[which] = faces[which][:, ::-1]


def _loops(faces: np.ndarray) -> list[list[int]]:
    """Boundaries of the holes, each in the order a face closing it must use."""
    directed, index, counts = _edges(faces)
    after: dict[int, list[int]] = {}
    for a, b in directed[counts[index] == 1].tolist():
        after.setdefault(b, []).append(a)
    loops = []
    for start in list(after):
        path, seen = [start], {start: 0}
        while after.get(path[-1]):
            point = after[path[-1]].pop()
            if point in seen:  # a closed loop; where two holes touch, each is taken apart
                at = seen[point]
                loops.append(path[at:])
                for gone in path[at + 1:]:
                    del seen[gone]
                del path[at + 1:]
            else:
                seen[point] = len(path)
                path.append(point)
    return loops


def _ears(points: np.ndarray) -> list[tuple[int, int, int]] | None:
    """Triangulate a polygon by cutting off ears, keeping its direction. None if it cannot."""
    following = np.roll(points, -1, axis=0)
    normal = np.cross(points, following).sum(axis=0)  # Newell's method
    length = np.linalg.norm(normal)
    if length < 1e-12:
        return None
    normal /= length
    u = np.cross(normal, np.eye(3)[np.argmin(np.abs(normal))])
    u /= np.linalg.norm(u)
    flat = points @ np.column_stack([u, np.cross(normal, u)])

    def cross(o: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        return (a[0] - o[0]) * (b[..., 1] - o[1]) - (a[1] - o[1]) * (b[..., 0] - o[0])

    left = list(range(len(points)))
    found = []
    at = misses = 0
    while len(left) > 3:
        i, j, k = (left[(at + step) % len(left)] for step in (0, 1, 2))
        a, b, c = flat[i], flat[j], flat[k]
        ear = cross(a, b, c) > 1e-12
        if ear:
            rest = flat[[p for p in left if p not in (i, j, k)]]
            ear = not ((cross(a, b, rest) >= 0) & (cross(b, c, rest) >= 0)
                       & (cross(c, a, rest) >= 0)).any()
        if ear:
            found.append((i, j, k))
            left.remove(j)
            misses = 0
        else:
            at += 1
            misses += 1
            if misses > len(left):
                return None
        at %= len(left)
    found.append(tuple(left))
    return found


def _is_flat(points: np.ndarray) -> bool:
    centred = points - points.mean(axis=0)
    values = np.linalg.svd(centred, full_matrices=False)[1]
    return len(values) < 3 or values[2] < 1e-4 * max(1.0, values[0])


def _fill(
    points: np.ndarray, faces: np.ndarray, shell: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Points, new faces, their shells and the number of holes closed."""
    owner = np.zeros(len(points), int)
    owner[faces.ravel()] = np.repeat(shell, 3)
    flat: dict[int, bool] = {}
    added: list[tuple[int, int, int]] = []
    shells: list[int] = []
    holes = 0
    for loop in _loops(faces):
        if not 3 <= len(loop) <= MAX_HOLE:
            continue
        number = int(owner[loop[0]])
        if number not in flat:
            flat[number] = _is_flat(points[np.unique(faces[shell == number])])
        if flat[number]:
            continue  # a sheet with no thickness: closing it would only double it
        ears = _ears(points[loop])
        if ears is None:  # too twisted to cut into ears: join every edge to the middle
            middle = len(points)
            points = np.vstack([points, points[loop].mean(axis=0)])
            new = [(a, b, middle) for a, b in zip(loop, loop[1:] + loop[:1], strict=True)]
        else:
            new = [(loop[a], loop[b], loop[c]) for a, b, c in ears]
        added += new
        shells += [number] * len(new)
        holes += 1
    return points, np.array(added, int).reshape(-1, 3), np.array(shells, int), holes


def _outward(points: np.ndarray, faces: np.ndarray, shell: np.ndarray) -> np.ndarray:
    """Which faces to flip so that shells face out, and cavities inside them face in."""
    corners = points[faces]
    volume = np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2]))
    count = shell.max() + 1
    total = np.bincount(shell, volume, count)
    low = np.full((count, 3), np.inf)
    high = np.full((count, 3), -np.inf)
    np.minimum.at(low, shell, corners.min(axis=1))
    np.maximum.at(high, shell, corners.max(axis=1))
    # Only a closed shell has a volume to judge it by; a loose piece of surface does not.
    closed = np.ones(count, bool)
    directed, _, _ = _edges(faces)
    edges = np.column_stack([np.repeat(shell, 3), np.sort(directed, axis=1)])
    edges, uses = np.unique(edges, axis=0, return_counts=True)
    closed[edges[uses % 2 == 1, 0]] = False
    turn = np.zeros(count, bool)
    outer_turned = []
    nested = []
    for number in range(count):
        around = (low < low[number]).all(axis=1) & (high > high[number]).all(axis=1)
        if around.any():
            nested.append((number, np.flatnonzero(around)))
        elif total[number] < 0 and closed[number]:
            turn[number] = True
            outer_turned.append(number)
    # A model saved wholly inside out has its cavities the wrong way round too.
    for number, around in nested:
        inverted = bool(np.isin(around, outer_turned).any())
        turn[number] = closed[number] and total[number] > 0 and inverted
    return turn[shell]


def repair(triangles: np.ndarray, codes: Mapping[int, str] | None = None) -> Repaired:
    """A repaired copy of a mesh. codes is its painting, renumbered to fit the result.

    A mesh with nothing wrong is returned as it was.
    """
    codes = dict(codes or {})
    points, faces = _weld(triangles)
    origin = np.arange(len(faces))  # which input face each face was

    ordered = np.sort(faces, axis=1)
    proper = (ordered[:, 0] != ordered[:, 1]) & (ordered[:, 1] != ordered[:, 2])
    empty = int((~proper).sum())
    faces, origin, ordered = faces[proper], origin[proper], ordered[proper]
    keep = np.sort(np.unique(ordered, axis=0, return_index=True)[1])
    duplicates = len(faces) - len(keep)
    faces, origin = faces[keep], origin[keep]
    if not len(faces):
        raise mesh.MeshError("nothing is left of the model after removing empty faces")

    shell, turned = _shells(faces)
    _flip(faces, turned)
    points, new, new_shell, holes = _fill(points, faces, shell)
    faces = np.vstack([faces, new])
    shell = np.r_[shell, new_shell].astype(int)
    outward = _outward(points, faces, shell)
    _flip(faces, outward)
    turned = turned ^ outward[: len(turned)]

    _, index, counts = _edges(faces)
    report = Report(
        empty, duplicates, int(turned.sum()), holes, len(new),
        int((counts == 1).sum()), int((counts > 2).sum()), int(shell.max()) + 1,
    )
    if not report.changed:
        return Repaired(triangles, codes, report)
    result = points[faces].astype(np.float32)
    painted = {}
    for number, (old, flipped) in enumerate(zip(origin.tolist(), turned.tolist(), strict=True)):
        if old in codes:
            painted[number] = paint.mirrored_code(codes[old]) if flipped else codes[old]
    return Repaired(result, painted, report)


def check(triangles: np.ndarray) -> Report:
    """What repair() would do, without changing anything."""
    return repair(triangles).report


def _save_stl(triangles: np.ndarray) -> Path:
    """Keep a repaired mesh as a file, so that a saved project can load it again."""
    face = np.zeros(len(triangles), mesh._BINARY_FACE)
    face["corners"] = triangles
    data = bytes(80) + len(triangles).to_bytes(4, "little") + face.tobytes()
    folder = config.config_file().with_name("repaired")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{hashlib.sha256(data).hexdigest()[:20]}.stl"
    handle, temporary = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path.resolve()


def repair_object(item: scene.PlateObject) -> Report:
    """Repair an object on the plate, in place. It is left untouched if nothing was wrong.

    The repaired mesh, with any cuts made so far, becomes the object's source file.
    """
    fixed = repair(item.triangles, item.paint)
    if fixed.report.changed:
        source = _save_stl(fixed.triangles) if item.source is not None else None
        item.triangles, item.paint = fixed.triangles, fixed.paint
        item.source = None if source is None else (source, 0)
        item.cuts = ()
        item._cache = item._adjacency = None
    return fixed.report
