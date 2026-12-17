"""Draw the plate and put the picture into sliced files, where printers look for it.

Formats, checked against their sources:
* G-code: the comment block of OrcaSlicer 2.4.2 (GCode/Thumbnails.hpp), which Moonraker reads.
  The sizes are the ones the file's own "; thumbnails = ..." setting asks for.
* .gcode.3mf: the plate PNGs and relationships of OrcaSlicer 2.4.2 (Format/bbs_3mf.cpp).

Only comment lines are added to G-code; a .gcode.3mf keeps its G-code byte for byte.
"""

import base64
import os
import re
import struct
import tempfile
import zipfile
import zlib
from collections.abc import Sequence
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from fleetslice import mesh, package, scene

PACKAGE_SIZES = (("Metadata/plate_1.png", 512), ("Metadata/plate_1_small.png", 128))
_RELS = "_rels/.rels"
_TYPES = "[Content_Types].xml"
_RELATIONS = (
    ("rel-2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
     "/Metadata/plate_1.png"),
    ("rel-4", "http://schemas.bambulab.com/package/2021/cover-thumbnail-middle",
     "/Metadata/plate_1.png"),
    ("rel-5", "http://schemas.bambulab.com/package/2021/cover-thumbnail-small",
     "/Metadata/plate_1_small.png"),
)
_SETTING = re.compile(rb"^; thumbnails = (.*)$", re.MULTILINE)


def render(
    meshes: Sequence[np.ndarray], colours: Sequence[str], width: int, height: int
) -> np.ndarray:
    """An RGBA picture, seen from the front right and above, on a transparent background."""
    w, h = width * 2, height * 2  # drawn at twice the size, then averaged to smooth edges
    triangles = np.concatenate(meshes).astype(np.float64)
    base = np.concatenate([
        np.tile([int(colour[i : i + 2], 16) for i in (1, 3, 5)], (len(part), 1))
        for part, colour in zip(meshes, colours, strict=True)
    ])
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    eye = np.array([0.45, -0.75, 0.55])
    eye /= np.linalg.norm(eye)
    right = np.cross([0, 0, 1], eye)
    right /= np.linalg.norm(right)
    view = np.column_stack([right, -np.cross(eye, right), eye])  # across, down, towards us
    light = np.array([0.3, -0.5, 0.8]) / np.linalg.norm([0.3, -0.5, 0.8])
    shade = base * (0.35 + 0.65 * np.abs(normals @ light))[:, None]

    points = triangles @ view
    low, high = points.min(axis=(0, 1)), points.max(axis=(0, 1))
    scale = 0.92 * min(w / max(high[0] - low[0], 1e-9), h / max(high[1] - low[1], 1e-9))
    points[..., :2] = (points[..., :2] - (low[:2] + high[:2]) / 2) * scale + [w / 2, h / 2]

    a, b, c = points[:, 0], points[:, 1], points[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    first = np.floor(points[..., :2].min(axis=1)).astype(int)
    span = (np.floor(points[..., :2].max(axis=1)).astype(int) - first + 1).max(axis=1)
    seen = np.abs(area) > 1e-9
    depth = np.full(w * h, -np.inf)
    colour = np.zeros((w * h, 3))
    # Triangles of similar size are filled together, over a square of pixels each.
    side = 1
    while seen.any() and side < 2 * max(w, h):
        side *= 2
        group = np.flatnonzero(seen & (span <= side))
        seen[group] = False
        dy, dx = (grid.ravel() for grid in np.mgrid[0:side, 0:side])
        step = max(1, 1_000_000 // len(dx))
        for start in range(0, len(group), step):
            n = group[start : start + step]
            x = first[n, 0, None] + dx
            y = first[n, 1, None] + dy
            px, py = x + 0.5, y + 0.5
            weights = []
            for p, q in ((b, c), (c, a), (a, b)):
                weights.append((
                    (q[n, 0, None] - p[n, 0, None]) * (py - p[n, 1, None])
                    - (q[n, 1, None] - p[n, 1, None]) * (px - p[n, 0, None])
                ) / area[n, None])
            u, v, s = weights
            z = u * a[n, 2, None] + v * b[n, 2, None] + s * c[n, 2, None]
            inside = (u >= -1e-9) & (v >= -1e-9) & (s >= -1e-9)
            inside &= (x >= 0) & (x < w) & (y >= 0) & (y < h)
            row, _ = np.nonzero(inside)
            pixel, near = (y * w + x)[inside], z[inside]
            np.maximum.at(depth, pixel, near)
            front = near == depth[pixel]
            colour[pixel[front]] = shade[n][row[front]]

    covered = np.isfinite(depth).reshape(height, 2, width, 2).sum(axis=(1, 3))
    total = colour.reshape(height, 2, width, 2, 3).sum(axis=(1, 3))
    image = np.zeros((height, width, 4), np.uint8)
    image[..., :3] = total / np.maximum(covered, 1)[..., None]
    image[..., 3] = covered * 255 // 4
    return image


def png_bytes(image: np.ndarray) -> bytes:
    """An RGBA array shaped (height, width, 4) as a PNG file."""
    height, width = image.shape[:2]

    def chunk(kind: bytes, data: bytes) -> bytes:
        check = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + check

    rows = b"".join(b"\0" + row.tobytes() for row in image)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def wanted_sizes(setting: str) -> list[tuple[int, int]]:
    """PNG sizes asked for by a "48x48/PNG, 300x300/PNG" setting; other formats are skipped."""
    found = []
    for item in setting.strip().strip('"').split(","):
        match = re.fullmatch(r"\s*(\d+)x(\d+)(?:/PNG)?\s*", item, re.IGNORECASE)
        if match and all(8 <= int(n) <= 1024 for n in match.groups()):
            found.append((int(match[1]), int(match[2])))
    return found


def gcode_block(image: np.ndarray) -> str:
    """One thumbnail as the comment lines OrcaSlicer writes."""
    height, width = image.shape[:2]
    text = base64.b64encode(png_bytes(image)).decode("ascii")
    rows = "".join(f"; {text[i : i + 78]}\n" for i in range(0, len(text), 78))
    return (f"; THUMBNAIL_BLOCK_START\n\n;\n; thumbnail begin {width}x{height} {len(text)}\n"
            f"{rows}; thumbnail end\n; THUMBNAIL_BLOCK_END\n\n")


def _replace_file(path: Path, write) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(handle)
    try:
        write(Path(temporary))
        os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _into_gcode(path: Path, meshes, colours) -> bool:
    data = path.read_bytes()
    setting = _SETTING.search(data)
    if not setting or re.search(rb"^; thumbnail(_\w+)? begin ", data, re.MULTILINE):
        return False
    sizes = wanted_sizes(setting[1].decode("ascii", "replace"))
    if not sizes:
        return False
    block = "".join(gcode_block(render(meshes, colours, *size)) for size in sizes).encode("ascii")
    header = re.search(rb"^; HEADER_BLOCK_END\r?\n", data, re.MULTILINE)
    at = header.end() if header else 0
    _replace_file(path, lambda new: new.write_bytes(data[:at] + block + data[at:]))
    return True


def _with_relations(text: bytes) -> bytes:
    """The relationships file with the thumbnail entries it lacks."""
    present = [(node.get("Id"), node.get("Type")) for node in ElementTree.fromstring(text)]
    ids = {found[0] for found in present}
    kinds = {found[1] for found in present}
    added = ""
    for wanted, kind, target in _RELATIONS:
        if kind in kinds:
            continue
        name, number = wanted, 0
        while name in ids:
            number += 1
            name = f"{wanted}-{number}"
        ids.add(name)
        added += f'<Relationship Target="{target}" Id="{name}" Type="{kind}"/>'
    end = text.rindex(b"</Relationships>")
    return text[:end] + added.encode("ascii") + text[end:]


def _into_package(path: Path, meshes, colours) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if PACKAGE_SIZES[0][0] in names or _RELS not in names or _TYPES not in names:
                return False
            pictures = {
                name: png_bytes(render(meshes, colours, size, size))
                for name, size in PACKAGE_SIZES if name not in names
            }
            changed = {_RELS: _with_relations(archive.read(_RELS))}
            types = archive.read(_TYPES)
            if b'Extension="png"' not in types:
                end = types.rindex(b"</Types>")
                changed[_TYPES] = (types[:end]
                                   + b'<Default Extension="png" ContentType="image/png"/>'
                                   + types[end:])

            entries = [
                (entry, changed.get(entry.filename) or archive.read(entry))
                for entry in archive.infolist()
            ]
    except (zipfile.BadZipFile, ElementTree.ParseError, ValueError, NotImplementedError,
            RuntimeError, EOFError, zlib.error) as error:
        raise package.PackageError(f"{path.name} is damaged: no picture was added") from error

    def write(new: Path) -> None:
        with zipfile.ZipFile(new, "w", zipfile.ZIP_DEFLATED) as out:
            for entry, data in entries:
                out.writestr(entry, data)
            for name, data in pictures.items():
                out.writestr(name, data)

    # Only after the archive is closed: Windows does not replace a file that is open.
    _replace_file(path, write)
    return True


def embed(path: Path, meshes: Sequence[np.ndarray], colours: Sequence[str]) -> bool:
    """Add pictures of the meshes to a sliced .gcode or .gcode.3mf file.

    meshes are triangle arrays as placed, with one "#RRGGBB" each. Returns False, changing
    nothing, if the file already has a picture or does not ask for one.
    Raises OSError, or package.PackageError for a damaged package.
    """
    if not meshes or not sum(map(len, meshes)) or sum(map(len, meshes)) > mesh.MAX_TRIANGLES:
        return False
    if package.is_package(path):
        return _into_package(path, meshes, colours)
    return _into_gcode(path, meshes, colours)


def embed_plate(path: Path, plate: scene.Plate, colours: Sequence[str]) -> bool:
    """embed() for a plate; colours holds one "#RRGGBB" per toolhead."""
    return embed(
        path,
        [item.placed() for item in plate.objects],
        [colours[min(item.toolhead, len(colours)) - 1] for item in plate.objects],
    )
