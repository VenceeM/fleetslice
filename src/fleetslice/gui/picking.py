"""Ray geometry for clicking in the 3D view."""

import numpy as np


def hit_triangle(
    origin: np.ndarray, direction: np.ndarray, triangles: np.ndarray
) -> tuple[int, float] | None:
    """The nearest triangle the ray enters, as (index, distance along direction)."""
    a = triangles[:, 0].astype(np.float64)
    edge1 = triangles[:, 1] - a
    edge2 = triangles[:, 2] - a
    p = np.cross(direction, edge2)
    determinant = np.einsum("ij,ij->i", edge1, p)
    usable = np.abs(determinant) > 1e-12
    inverse = np.where(usable, 1 / np.where(usable, determinant, 1), 0)
    offset = origin - a
    u = np.einsum("ij,ij->i", offset, p) * inverse
    q = np.cross(offset, edge1)
    v = (q @ direction) * inverse
    distance = np.einsum("ij,ij->i", edge2, q) * inverse
    hit = usable & (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 0)
    if not hit.any():
        return None
    index = int(np.where(hit, distance, np.inf).argmin())
    return index, float(distance[index])


def on_plane(origin: np.ndarray, direction: np.ndarray, z: float) -> np.ndarray | None:
    """Where the ray crosses the horizontal plane at height z."""
    if abs(direction[2]) < 1e-9:
        return None
    distance = (z - origin[2]) / direction[2]
    return origin + distance * direction if distance > 0 else None
