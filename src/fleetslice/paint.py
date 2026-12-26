"""Per-triangle toolhead painting, stored the way Orca's `paint_color` 3MF attribute writes it.

An object's paint is a mapping from triangle number to a code string. A code is a tree: a leaf is
a toolhead (0 = not painted, the object's own toolhead) and a node splits its triangle into two
or four children. So a large triangle can carry fine detail without changing the mesh.

Codes are relative to the vertex order of the loaded model. The mapping is never modified in
place, only replaced, so copies of an object (duplicate, undo) can share it.

The tools take a scene.PlateObject. Points and heights are bed coordinates in mm, as placed.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from fleetslice.scene import PlateObject

TOOLHEADS = 4
MAX_DEPTH = 10  # subdivisions made by the tools: 1/1024 of a triangle's side
_MAX_READ_DEPTH = 20
_MAX_CODE = 200_000

# A node is a toolhead, or (split sides 1 or 3, special side, children).
Node = int | tuple

_LEAVES = ("0", "4", "8", "0C", "1C")


def code_for(toolhead: int) -> str:
    """The code of a whole triangle painted with this toolhead."""
    return _LEAVES[toolhead]


# Geometry and codes. Verified against Snapmaker Orca 2.4.2 by slicing.

def _children(corners: np.ndarray, sides: int, special: int) -> list[np.ndarray]:
    """Child triangles in the order their codes are written. corners: (3, any)."""
    a, b, c = (corners[(special + i) % 3] for i in range(3))
    if sides == 1:
        middle = (b + c) / 2
        return [np.array((a, b, middle)), np.array((middle, c, a))]
    ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
    return [np.array(t) for t in ((a, ab, ca), (ab, b, bc), (bc, c, ca), (ab, bc, ca))]


def _permuted(node: Node, order: tuple[int, ...]) -> Node:
    """The same colours on a triangle whose vertex i is the old vertex order[i]."""
    if isinstance(node, int):
        return node
    sides, special, children = node
    old = np.eye(3)
    new = old[list(order)]
    before = _children(old, sides, special)
    for turned in range(3):
        after = _children(new, sides, turned)
        matches = []
        for child in after:
            for index, other in enumerate(before):
                same = (child[:, None] == other[None]).all(axis=2)
                if same.any(axis=1).all():
                    matches.append(
                        _permuted(children[index], tuple(int(row.argmax()) for row in same))
                    )
                    break
        if len(matches) == len(after):
            return sides, turned, tuple(matches)
    raise ValueError("cannot reorder paint")


@lru_cache(maxsize=65536)
def _decode(code: str) -> Node:
    """Raises ValueError. Two-sided splits become two one-sided ones, which can be mirrored."""
    if len(code) > _MAX_CODE:
        raise ValueError("paint code is too long")
    position = len(code)  # codes are read from the end

    def nibble() -> int:
        nonlocal position
        position -= 1
        if position < 0:
            raise ValueError("paint code ends early")
        return int(code[position], 16)

    def node(depth: int) -> Node:
        value = nibble()
        sides = value & 3
        if not sides:
            state = value >> 2
            if state == 3:
                more = nibble()
                state += more
                while more == 15:
                    more = nibble()
                    state += more
            return state if state <= TOOLHEADS else 0
        # A two-sided split is rewritten as two levels; the result must be readable too.
        if depth + (sides == 2) >= _MAX_READ_DEPTH:
            raise ValueError("paint code nests too deeply")
        special = value >> 2
        if special > 2:
            raise ValueError("bad paint code")
        below = depth + (2 if sides == 2 else 1)
        children = [node(below) for _ in range(sides + 1)][::-1]
        if sides == 2:
            first, second, third = children
            inner = (1, 0, (_permuted(first, (2, 0, 1)), second))
            return 1, (special + 1) % 3, (third, inner)
        return sides, special, tuple(children)

    found = node(0)
    if position:
        raise ValueError("paint code has extra characters")
    return found


def _encode(node: Node) -> str:
    if isinstance(node, int):
        return _LEAVES[node]
    sides, special, children = node
    return "".join(map(_encode, children)) + f"{sides | special << 2:X}"


def _leaves(node: Node, corners: np.ndarray) -> Iterable[tuple[np.ndarray, int]]:
    if isinstance(node, int):
        yield corners, node
        return
    sides, special, children = node
    for child, part in zip(children, _children(corners, sides, special), strict=True):
        yield from _leaves(child, part)


@lru_cache(maxsize=65536)
def _states(code: str) -> frozenset[int]:
    return frozenset(state for _, state in _leaves(_decode(code), np.eye(3)))


def normalise(code: str) -> str:
    """A code checked and in the form the tools write; "0" means unpainted.

    Toolheads above 4 become unpainted. Raises ValueError for anything that is not a code.
    """
    if not isinstance(code, str):
        raise ValueError("paint code must be text")
    return _encode(_decode(code))


def mirrored_code(code: str) -> str:
    """The code for the same triangle with its vertices in reverse order."""
    return _encode(_permuted(_decode(code), (2, 1, 0)))


# Reading an object's paint

def used(item: PlateObject) -> set[int]:
    """Toolheads this object prints with."""
    count = len(item.triangles)
    painted, plain = 0, False
    heads: set[int] = set()
    codes = set()  # a painting has few different codes, over very many triangles
    for face, code in item.paint.items():
        if 0 <= face < count:
            painted += 1
            codes.add(code)
    for code in codes:
        states = _states(code)
        heads |= states - {0}
        plain |= 0 in states
    if plain or painted < count:
        heads.add(item.toolhead)
    return heads


def _model_order(item: PlateObject) -> np.ndarray:
    """item.placed() with each triangle's vertices in the order the codes refer to."""
    placed = item.placed()
    return placed[:, ::-1] if sum(item.mirrored) % 2 else placed


def leaves(item: PlateObject) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """What to draw: triangles (n, 3, xyz) as placed, toolhead of each, and its source face."""
    base = _model_order(item)
    plain = np.ones(len(base), bool)  # faces drawn as they are, in one colour
    own = np.full(len(base), item.toolhead)
    triangles, heads, faces = [], [], []
    for face, code in item.paint.items():
        if 0 <= face < len(base):
            node = _decode(code)
            if isinstance(node, int):  # not split: no geometry to make, which is much faster
                own[face] = node or item.toolhead
                continue
            plain[face] = False
            for corners, state in _leaves(node, base[face].astype(np.float64)):
                triangles.append(corners)
                heads.append(state or item.toolhead)
                faces.append(face)
    painted = np.array(triangles, np.float32).reshape(-1, 3, 3)
    everything = np.concatenate([base[plain], painted])
    if sum(item.mirrored) % 2:
        everything = everything[:, ::-1]
    return (
        everything,
        np.r_[own[plain], heads].astype(np.uint8),
        np.r_[np.flatnonzero(plain), faces].astype(np.int64),
    )


# Tools. Each returns whether anything changed; toolhead 0 removes paint.

def _check(item: PlateObject, toolhead: int, face: int | None = None) -> None:
    if not 0 <= toolhead <= TOOLHEADS:
        raise ValueError(f"toolhead must be from 0 to {TOOLHEADS}")
    if face is not None and not 0 <= face < len(item.triangles):
        raise ValueError("no such face")


def _store(item: PlateObject, codes: Mapping[int, str]) -> bool:
    """Replace the paint of the given faces."""
    paint = dict(item.paint)
    for face, code in codes.items():
        if code == "0":
            paint.pop(face, None)
        else:
            paint[face] = code
    if paint == item.paint:
        return False
    item.paint = paint
    return True


def paint_faces(item: PlateObject, faces: Iterable[int], toolhead: int) -> bool:
    """Colour whole triangles."""
    faces = [int(face) for face in faces]
    for face in faces:
        _check(item, toolhead, face)
    return _store(item, dict.fromkeys(faces, _LEAVES[toolhead]))


def clear(item: PlateObject) -> bool:
    changed = bool(item.paint)
    item.paint = {}
    return changed


def _adjacency(item: PlateObject) -> tuple[np.ndarray, np.ndarray]:
    """Faces sharing an edge, as (start, neighbours): those of f are [start[f]:start[f + 1]]."""
    cache = item._adjacency
    if cache is None or cache[0] is not item.triangles:
        count = len(item.triangles)
        _, vertex = np.unique(item.triangles.reshape(-1, 3), axis=0, return_inverse=True)
        faces = vertex.reshape(-1, 3)
        edges = np.sort(np.stack([faces, faces[:, [1, 2, 0]]], axis=2).reshape(-1, 2), axis=1)
        order = np.lexsort((edges[:, 1], edges[:, 0]))
        edges, owner = edges[order], np.repeat(np.arange(count), 3)[order]
        # Consecutive entries with the same edge are neighbours; enough to join them all.
        same = (edges[1:] == edges[:-1]).all(axis=1)
        first, second = owner[:-1][same], owner[1:][same]
        source, target = np.r_[first, second], np.r_[second, first]
        order = np.argsort(source, kind="stable")
        start = np.r_[0, np.cumsum(np.bincount(source, minlength=count))]
        cache = item._adjacency = item.triangles, start, target[order]
    return cache[1], cache[2]


def _connected(item: PlateObject, face: int, allowed: Callable[[int, int], bool]) -> list[int]:
    """Faces reachable from face, crossing an edge only where allowed(from, to)."""
    start, neighbours = _adjacency(item)
    seen, queue = {face}, [face]
    while queue:
        here = queue.pop()
        for there in neighbours[start[here] : start[here + 1]].tolist():
            if there not in seen and allowed(here, there):
                seen.add(there)
                queue.append(there)
    return list(seen)


def fill(item: PlateObject, face: int, toolhead: int, angle: float = 30.0) -> bool:
    """Flood fill from face, stopping at edges that bend by more than angle degrees."""
    _check(item, toolhead, face)
    placed = item.placed().astype(np.float64)
    normals = np.cross(placed[:, 1] - placed[:, 0], placed[:, 2] - placed[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    limit = np.cos(np.radians(angle)) - 1e-6
    found = _connected(item, face, lambda a, b: float(normals[a] @ normals[b]) >= limit)
    return _store(item, dict.fromkeys(found, _LEAVES[toolhead]))


def _distances(triangles: np.ndarray, point: np.ndarray) -> np.ndarray:
    """Distance from a point to each triangle (n, 3, 3)."""
    a = triangles[:, 0]
    normal = np.cross(triangles[:, 1] - a, triangles[:, 2] - a)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    height = ((point - a) * normal).sum(axis=1)
    projected = point - height[:, None] * normal
    inside = np.linalg.norm(normal, axis=1) > 0
    nearest = np.full(len(triangles), np.inf)
    for i in range(3):
        start = triangles[:, i]
        edge = triangles[:, (i + 1) % 3] - start
        along = ((point - start) * edge).sum(axis=1) / np.maximum((edge**2).sum(axis=1), 1e-12)
        closest = start + np.clip(along, 0, 1)[:, None] * edge
        nearest = np.minimum(nearest, np.linalg.norm(point - closest, axis=1))
        inside &= (np.cross(edge, projected - start) * normal).sum(axis=1) >= 0
    return np.where(inside, np.abs(height), nearest)


def _stamp(
    node: Node,
    corners: np.ndarray,
    toolhead: int,
    region: tuple[Callable, Callable, Callable],
    detail: float,
    depth: int = 0,
) -> Node:
    """Paint the part of a triangle in a region given as (covers, misses, holds_point)."""
    covers, misses, holds = region
    if node == toolhead or misses(corners):
        return node
    if covers(corners):
        return toolhead
    if isinstance(node, int):
        longest = max(np.linalg.norm(corners[i] - corners[i - 1]) for i in range(3))
        if longest <= detail or depth >= MAX_DEPTH:
            return toolhead if holds(corners.mean(axis=0)) else node
        sides, special, children = 3, 0, (node,) * 4
    else:
        sides, special, children = node
    new = tuple(
        _stamp(child, part, toolhead, region, detail, depth + 1)
        for child, part in zip(children, _children(corners, sides, special), strict=True)
    )
    if isinstance(new[0], int) and all(child == new[0] for child in new):
        return new[0]
    return sides, special, new


def _apply(
    item: PlateObject, faces: Iterable[int], toolhead: int, region: tuple, detail: float
) -> bool:
    base = _model_order(item).astype(np.float64)
    codes = {}
    for face in faces:
        node = _decode(item.paint.get(face, "0"))
        codes[face] = _encode(_stamp(node, base[face], toolhead, region, detail))
    return _store(item, codes)


def brush(
    item: PlateObject,
    face: int,
    point: np.ndarray,
    radius: float,
    toolhead: int,
    detail: float | None = None,
) -> bool:
    """Paint the surface within radius of a point picked on face.

    Only surface connected to that face is painted, so the far side of a thin wall is left
    alone. Triangles crossing the rim are subdivided until their sides are at most detail mm.
    """
    _check(item, toolhead, face)
    if not radius > 0:
        raise ValueError("radius must be positive")
    point = np.asarray(point, np.float64)
    detail = max(detail or radius / 4, 0.1)
    placed = item.placed()
    # Only triangles whose bounding box reaches the sphere need the exact distance.
    close = np.flatnonzero(
        (placed.min(axis=1) <= point + radius).all(axis=1)
        & (placed.max(axis=1) >= point - radius).all(axis=1)
    )
    near = np.zeros(len(placed), bool)
    near[close[_distances(placed[close].astype(np.float64), point) <= radius]] = True
    near[face] = True
    faces = _connected(item, face, lambda _, there: bool(near[there]))
    target = point.tolist()

    def covers(t: np.ndarray) -> bool:
        return all(math.dist(corner, target) <= radius for corner in t.tolist())

    def misses(t: np.ndarray) -> bool:
        # Settle the clear cases first: the exact distance is slow one triangle at a time.
        corners = t.tolist()
        if any(math.dist(corner, target) <= radius for corner in corners):
            return False
        middle = [sum(axis) / 3 for axis in zip(*corners, strict=True)]
        reach = max(math.dist(corner, middle) for corner in corners)
        return math.dist(middle, target) - reach > radius or bool(
            _distances(t[None], point)[0] > radius
        )

    region = covers, misses, lambda p: math.dist(p.tolist(), target) <= radius
    return _apply(item, faces, toolhead, region, detail)


def paint_height(
    item: PlateObject, low: float, high: float, toolhead: int, detail: float = 0.5
) -> bool:
    """Paint the surface between two heights above the bed."""
    _check(item, toolhead)
    if not high > low:
        raise ValueError("the upper height must be above the lower one")
    z = item.placed()[..., 2]
    crossing = (z.max(axis=1) > low) & (z.min(axis=1) < high)
    level = (z.min(axis=1) >= low - 1e-4) & (z.max(axis=1) <= high + 1e-4)
    region = (
        lambda t: bool(t[:, 2].min() >= low - 1e-4 and t[:, 2].max() <= high + 1e-4),
        lambda t: bool(t[:, 2].max() <= low or t[:, 2].min() >= high),
        lambda p: bool(low <= p[2] <= high),
    )
    faces = np.flatnonzero(crossing | level).tolist()
    return _apply(item, faces, toolhead, region, max(detail, 0.1))
