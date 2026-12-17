"""Read STL, OBJ and 3MF models as triangles shaped (faces, 3 corners, xyz), in mm."""

import lzma
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from printbridge import paint

SUFFIXES = (".stl", ".obj", ".3mf")
_CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
_PRODUCTION_PATH = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"
_MAIN_MODEL = "3D/3dmodel.model"
# Painted toolheads, as written by Orca/Bambu and by PrusaSlicer.
_PAINT = ("paint_color", "{http://schemas.slic3r.org/3mf/2017/06}mmu_segmentation")
_UNITS = {"micron": 0.001, "millimeter": 1, "centimeter": 10,
          "inch": 25.4, "foot": 304.8, "meter": 1000}

# Far beyond any printable model; they stop a damaged or hostile file from filling memory.
MAX_BYTES = 512 * 1024 * 1024  # a file, or everything unpacked from a 3MF
MAX_TRIANGLES = 10_000_000
MAX_COORDINATE = 1e5  # mm

_BINARY_FACE = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("extra", "<u2")])


class MeshError(Exception):
    """A model file could not be read."""


@dataclass(frozen=True)
class Part:
    """One object found in a model file."""

    name: str
    triangles: np.ndarray
    toolhead: int | None = None  # as saved in an Orca/Bambu 3MF
    paint: dict[int, str] = field(default_factory=dict)  # triangle number to paint code


def load(path: Path) -> list[Part]:
    """Every object in an STL, OBJ or 3MF file, in the file's own coordinates."""
    suffix = path.suffix.lower()
    if path.stat().st_size > MAX_BYTES:
        raise MeshError(f"{path.name} is too large to open")
    if suffix == ".3mf":
        return _load_3mf(path)
    if suffix not in SUFFIXES:
        raise MeshError(f"{path.name}: only STL, OBJ and 3MF files can be opened")
    triangles = load_obj(path) if suffix == ".obj" else load_stl(path)
    return [Part(path.stem, triangles)]


def load_stl(path: Path) -> np.ndarray:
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
    return _checked(triangles, path)


def load_obj(path: Path) -> np.ndarray:
    """All faces of an OBJ file as one object; polygons are split as fans."""
    vertices: list[list[str]] = []
    faces: list[tuple[int, int, int]] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            words = line.split()
            if not words:
                continue
            if words[0] == "v":
                vertices.append(words[1:4])
            elif words[0] == "f":
                corners = []
                for word in words[1:]:
                    index = int(word.split("/")[0])
                    # Positive indices count from 1, negative ones back from the latest vertex.
                    index = index - 1 if index > 0 else len(vertices) + index
                    if index < 0:
                        raise IndexError(index)
                    corners.append(index)
                faces.extend(
                    (corners[0], b, c) for b, c in zip(corners[1:], corners[2:], strict=False)
                )
        points = np.array(vertices, np.float32).reshape(-1, 3)
        triangles = points[np.array(faces, np.int64).reshape(-1, 3)]
    except (ValueError, IndexError, OverflowError) as error:
        raise MeshError(f"{path.name} is not a valid OBJ file") from error
    return _checked(triangles, path)


def _checked(triangles: np.ndarray, path: Path) -> np.ndarray:
    if not len(triangles):
        raise MeshError(f"{path.name} contains no triangles")
    if not (np.isfinite(triangles).all() and np.abs(triangles).max() <= MAX_COORDINATE):
        raise MeshError(f"{path.name} contains invalid coordinates")
    return triangles


def _matrix(text: str | None) -> np.ndarray:
    """A 3MF transform as a 4x4 matrix acting on row vectors."""
    matrix = np.eye(4)
    if text:
        matrix[:, :3] = np.array(text.split(), float).reshape(4, 3)
    return matrix


def _paint_codes(elements: list, flipped: bool) -> dict[int, str]:
    """Painting of a mesh's triangles. A code that cannot be read is left unpainted."""
    codes = {}
    for face, element in enumerate(elements):
        text = element.get(_PAINT[0]) or element.get(_PAINT[1])
        if text:
            try:
                code = paint.normalise(text)
                codes[face] = paint.mirrored_code(code) if flipped else code
            except ValueError:
                continue
    return {face: code for face, code in codes.items() if code != "0"}


def _orca_settings(archive: zipfile.ZipFile) -> dict[str, tuple[dict, set[str]]]:
    """Object id to (its metadata, ids of parts that are not printed geometry)."""
    try:
        root = ElementTree.fromstring(archive.read("Metadata/model_settings.config"))
    except KeyError:
        return {}

    def metadata(node) -> dict:
        return {m.get("key"): m.get("value") for m in node.findall("metadata")}

    return {
        node.get("id"): (
            metadata(node),
            {p.get("id") for p in node.findall("part")
             if p.get("subtype", "normal_part") != "normal_part"},
        )
        for node in root.findall("object")
    }


def _load_3mf(path: Path) -> list[Part]:
    try:
        with zipfile.ZipFile(path) as archive:
            return _read_3mf(archive, path)
    except (
        zipfile.BadZipFile, ElementTree.ParseError, zlib.error, lzma.LZMAError, EOFError,
        KeyError, ValueError, TypeError, IndexError, OverflowError,
        RuntimeError,  # an encrypted or unsupported archive
    ) as error:
        raise MeshError(f"{path.name} is not a valid 3MF file") from error


def _read_3mf(archive: zipfile.ZipFile, path: Path) -> list[Part]:
    if sum(entry.file_size for entry in archive.infolist()) > MAX_BYTES:
        raise MeshError(f"{path.name} is too large to open")
    models: dict[str, tuple[ElementTree.Element, dict]] = {}
    budget = MAX_TRIANGLES  # components can repeat one mesh without limit
    visits = 100_000

    def model(name: str) -> tuple[ElementTree.Element, dict]:
        if name not in models:
            root = ElementTree.fromstring(archive.read(name))
            objects = {o.get("id"): o for o in root.iter(f"{_CORE}object")}
            models[name] = root, objects
        return models[name]

    def meshes(name: str, object_id: str, matrix: np.ndarray, skip: set[str], depth: int):
        nonlocal budget, visits
        visits -= 1
        if depth > 16 or visits < 0:
            raise ValueError("components nest too deeply")
        node = model(name)[1][object_id]
        mesh_node = node.find(f"{_CORE}mesh")
        if mesh_node is not None:
            points = np.array(
                [[v.get(a) for a in "xyz"] for v in mesh_node.iter(f"{_CORE}vertex")], float
            ).reshape(-1, 3)
            elements = list(mesh_node.iter(f"{_CORE}triangle"))
            faces = np.array(
                [[t.get(a) for a in ("v1", "v2", "v3")] for t in elements], np.int64
            ).reshape(-1, 3)
            if len(faces) and faces.min() < 0:
                raise IndexError("negative vertex index")
            budget -= len(faces)
            if budget < 0:
                raise MeshError(f"{path.name} has too many triangles to open")
            triangles = (points @ matrix[:3, :3] + matrix[3, :3])[faces]
            # A mirroring transform turns faces inside out unless the winding flips too.
            flipped = np.linalg.det(matrix[:3, :3]) < 0
            yield triangles[:, ::-1] if flipped else triangles, _paint_codes(elements, flipped)
        for component in node.iter(f"{_CORE}component"):
            if component.get("objectid") in skip:
                continue
            target = component.get(_PRODUCTION_PATH, name).lstrip("/")
            yield from meshes(
                target, component.get("objectid"),
                _matrix(component.get("transform")) @ matrix, set(), depth + 1,
            )

    root = model(_MAIN_MODEL)[0]
    scale = _UNITS[root.get("unit", "millimeter")]
    settings = _orca_settings(archive)
    parts = []
    for item in root.findall(f"{_CORE}build/{_CORE}item"):
        if item.get("printable") == "0":
            continue
        object_id = item.get("objectid")
        metadata, skip = settings.get(object_id, ({}, set()))
        found = list(meshes(_MAIN_MODEL, object_id, _matrix(item.get("transform")), skip, 0))
        if not found:
            continue
        codes, offset = {}, 0
        for piece, painted in found:
            codes |= {offset + face: code for face, code in painted.items()}
            offset += len(piece)
        triangles = (np.concatenate([piece for piece, _ in found]) * scale).astype(np.float32)
        name = metadata.get("name") or model(_MAIN_MODEL)[1][object_id].get("name") or path.stem
        extruder = int(metadata.get("extruder") or 0)
        parts.append(Part(name, _checked(triangles, path), extruder or None, codes))
    if not parts:
        raise MeshError(f"{path.name} contains no printable objects")
    return parts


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
