"""Read STL models for the preview."""

from pathlib import Path

import numpy as np

_BINARY_FACE = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("extra", "<u2")])


class MeshError(Exception):
    """A model file could not be read."""


def load_stl(path: Path) -> np.ndarray:
    """Return the triangles as an array shaped (faces, 3 corners, xyz), in mm."""
    data = path.read_bytes()
    count = int.from_bytes(data[80:84], "little") if len(data) >= 84 else -1
    # Size, not the "solid" prefix, identifies binary: some binary files start with it too.
    if len(data) == 84 + count * _BINARY_FACE.itemsize:
        triangles = np.frombuffer(data, _BINARY_FACE, count, offset=84)["corners"].copy()
    else:
        try:
            points = [
                line.split()[1:4]
                for line in data.decode("ascii").splitlines()
                if line.lstrip().startswith("vertex")
            ]
            triangles = np.array(points, dtype=np.float32).reshape(-1, 3, 3)
        except ValueError as error:
            raise MeshError(f"{path.name} is not a valid STL file") from error
    if not len(triangles):
        raise MeshError(f"{path.name} contains no triangles")
    return triangles


def centred_on_bed(triangles: np.ndarray, bed: tuple[float, float]) -> np.ndarray:
    """Move a model to the middle of the bed, resting on it."""
    low = triangles.min(axis=(0, 1))
    high = triangles.max(axis=(0, 1))
    shift = np.array([bed[0] / 2, bed[1] / 2, 0]) - [*(low[:2] + high[:2]) / 2, low[2]]
    return triangles + shift.astype(np.float32)


def face_colours(triangles: np.ndarray, base: tuple[float, float, float]) -> np.ndarray:
    """One RGBA colour per face, lit from above and to one side."""
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    light = np.array([0.3, -0.5, 0.8], np.float32)
    # abs: many STL files wind some faces backwards, which should not turn them black.
    brightness = 0.35 + 0.65 * np.abs(normals @ (light / np.linalg.norm(light)))
    colours = np.ones((len(triangles), 4), np.float32)
    colours[:, :3] = np.outer(brightness, base)
    return colours
