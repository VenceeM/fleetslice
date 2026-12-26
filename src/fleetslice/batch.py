"""Personalised pieces: one model, many names, raised lettering on its top face.

Names are grouped by the piece's colour, one colour to a plate. On a printer with several
toolheads the lettering is painted with a second one. Needs a Qt application for the fonts.
"""

import csv
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import manifold3d
import numpy as np
from PySide6.QtGui import QFont, QPainterPath

from fleetslice import orders, paint, scene

COLOURS = {
    "white": "#FFFFFF", "black": "#1A1A1A", "gray": "#8A8D91", "red": "#D32F2F",
    "orange": "#F57C00", "yellow": "#FDD835", "gold": "#C9A227", "green": "#2E9E4F",
    "avocado green": "#6B8E23", "mint": "#98E0C0", "teal": "#128C8C", "sky blue": "#6EC1F0",
    "blue": "#1E63D6", "navy": "#14285A", "purple": "#7B3FBF", "lavender": "#B9A3E3",
    "pink": "#F48FB1", "hot pink": "#E91E78", "beige": "#E3CDA4", "brown": "#6D4326",
    "silver": "#B8BEC6",
}
MIN_LETTERS = 3.5  # mm; smaller lettering is hard to read
MAX_PIECES = 500


class BatchError(ValueError):
    """Names or a model that cannot be made into plates."""


@dataclass(frozen=True)
class Piece:
    name: str
    colour: str  # key of COLOURS, or "" if none was given
    text_colour: str


@dataclass(frozen=True)
class Style:
    font: str = "sans-serif"
    italic: bool = False
    bold: bool = True
    height: float = 1.0  # mm the lettering stands out
    weight: float = 0.0  # mm added around every stroke
    size: float = 100.0  # percent of the largest that fits
    margin: float = 1.5  # mm kept clear around the lettering
    dx: float = 0.0
    dy: float = 0.0


@dataclass
class BatchPlate:
    plate: scene.Plate
    pieces: list[Piece]
    heads: dict[str, int]  # colour to toolhead, counting from 1

    @property
    def colour(self) -> str:
        return self.pieces[0].colour


def _colour(text: str) -> str:
    key = " ".join(text.lower().split())
    key = {"grey": "gray", "violet": "purple", "cream": "beige"}.get(key, key)
    if key not in COLOURS:
        raise BatchError(f"unknown colour {text!r}; known: {', '.join(COLOURS)}")
    return key


def parse(text: str) -> list[Piece]:
    """Read a pasted list.

    "Name", "Name - colour", "Name - colour, text colour", each optionally ending "x3".
    A line "Color: purple" sets the colour of the lines after it; "1)" numbering is ignored.
    """
    pieces, current = [], ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if header := re.fullmatch(r"colou?r\s*:\s*(.+)", line, re.I):
            current = _colour(header[1])
            continue
        line = re.sub(r"^\d+\s*[).]\s*", "", line)
        count = 1
        if times := re.search(r"\s+[x×]\s*(\d+)$", line, re.I):
            count, line = int(times[1]), line[: times.start()]
        name, colour, text_colour = line.strip(), current, ""
        if " - " in name:
            name, _, colours = name.rpartition(" - ")
            first, _, second = colours.partition(",")
            colour = _colour(first)
            text_colour = _colour(second) if second.strip() else ""
        name = name.strip()
        if not name:
            continue
        if not text_colour:
            light = colour in ("white", "yellow", "beige", "silver", "mint", "lavender", "")
            text_colour = "black" if light else "white"
        if len(pieces) + count > MAX_PIECES:
            raise BatchError(f"at most {MAX_PIECES} pieces at a time")
        pieces += [Piece(name, colour, text_colour)] * count
    return pieces


def _solid(triangles: np.ndarray) -> manifold3d.Manifold:
    points = np.asarray(triangles, np.float32).reshape(-1, 3) + np.float32(0)
    vertices, index = np.unique(points, axis=0, return_inverse=True)
    mesh = manifold3d.Mesh(vert_properties=vertices,
                           tri_verts=index.reshape(-1, 3).astype(np.uint32))
    solid = manifold3d.Manifold(mesh)
    if solid.is_empty():
        raise BatchError("the model is not a closed solid; repair it first")
    return solid


def top_face(triangles: np.ndarray) -> tuple[float, float, float, float, float]:
    """x0, y0, x1, y1 and height of the flat area facing up at the top of the model."""
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    length = np.linalg.norm(normals, axis=1)
    top = float(triangles[..., 2].max())
    flat = (normals[:, 2] > 0.999 * length) & (triangles[..., 2].min(axis=1) > top - 0.01)
    if not flat.any():
        raise BatchError("the model has no flat top face; lay it flat first")
    points = triangles[flat].reshape(-1, 3)
    (x0, y0), (x1, y1) = points[:, :2].min(axis=0), points[:, :2].max(axis=0)
    return float(x0), float(y0), float(x1), float(y1), top


def _area(points: list[tuple[float, float]]) -> float:
    """Twice the signed area: positive for an anticlockwise outline."""
    pairs = zip(points, points[1:] + points[:1], strict=True)
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairs)


def lettering(name: str, style: Style, width: float, depth: float):
    """The name as a flat outline centred on 0, 0, fitted into width x depth mm.

    Returns the outline and its letter height in mm.
    """
    font = QFont(style.font)
    font.setPixelSize(200)
    font.setBold(style.bold)
    font.setItalic(style.italic)
    path = QPainterPath()
    path.addText(0, 0, font, name)
    contours = [[(p.x(), -p.y()) for p in polygon.toList()] for polygon in path.toSubpathPolygons()]
    contours = [points for points in contours if len(points) > 2]
    if not contours:
        raise BatchError(f"{name!r} has no characters this font can draw")
    # Outlines are filled where they wind anticlockwise. TrueType and OpenType fonts wind
    # opposite ways, so go by the largest outline, which is never a hole.
    if _area(max(contours, key=lambda c: abs(_area(c)))) < 0:
        contours = [points[::-1] for points in contours]
    shape = manifold3d.CrossSection(contours)
    x0, y0, x1, y1 = shape.bounds()
    turned = depth > width  # run along the longer side
    long, short = (depth, width) if turned else (width, depth)
    room_long, room_short = long - 2 * style.margin, short - 2 * style.margin
    if min(room_long, room_short) <= 0:
        raise BatchError("the top face is too small for the margin")
    scale = min(room_long / (x1 - x0), room_short / (y1 - y0)) * style.size / 100
    shape = shape.translate((-(x0 + x1) / 2, -(y0 + y1) / 2)).scale((scale, scale))
    if style.weight:
        shape = shape.offset(style.weight, manifold3d.JoinType.Round)
    if turned:
        shape = shape.rotate(90)
    return shape, (y1 - y0) * scale


def piece_object(
    model: np.ndarray, piece: Piece, style: Style, heads: dict[str, int]
) -> tuple[scene.PlateObject, list[str]]:
    """The model with the name raised on it, and anything the user should check."""
    body = _solid(model)
    x0, y0, x1, y1, top = top_face(model)
    shape, letters = lettering(piece.name, style, x1 - x0, y1 - y0)
    sunk = 0.05  # into the face, so the two join
    text = shape.extrude(style.height + sunk).translate(
        ((x0 + x1) / 2 + style.dx, (y0 + y1) / 2 + style.dy, top - sunk)
    )
    joined = body + text
    warnings = []
    if len(joined.decompose()) > len(body.decompose()):
        warnings.append(f"{piece.name}: some letters do not touch the model")
    if letters < MIN_LETTERS:
        warnings.append(f"{piece.name}: lettering is only {letters:.1f} mm tall")
    result = joined.to_mesh()
    vertices = np.asarray(result.vert_properties, np.float32)[:, :3]
    triangles = vertices[np.asarray(result.tri_verts, np.int64)]
    item = scene.PlateObject(piece.name, triangles, toolhead=heads.get(piece.colour, 1))
    head = heads.get(piece.text_colour, item.toolhead)
    if head != item.toolhead:
        raised = np.flatnonzero(triangles[..., 2].mean(axis=1) > top + 0.01)
        paint.paint_faces(item, raised.tolist(), head)
    return item, warnings


def build(
    model: np.ndarray, pieces: Sequence[Piece], style: Style, bed: scene.Bed
) -> tuple[list[BatchPlate], list[str]]:
    """Lay the pieces out on as many plates as they need, one piece colour to a plate."""
    if not pieces:
        raise BatchError("type at least one name")
    every = list(dict.fromkeys([p.colour for p in pieces] + [p.text_colour for p in pieces]))
    fixed = None  # one loading for all the plates, when the printer can hold every colour
    if len(every) <= bed.toolheads:
        fixed = {colour: number for number, colour in enumerate(every, 1)}
    plates, warnings, made = [], [], {}
    for colour in dict.fromkeys(p.colour for p in pieces):
        group = [p for p in pieces if p.colour == colour]
        while group:
            if bed.toolheads == 1:
                heads = {name: 1 for name in every}
            elif fixed:
                heads = fixed
            else:  # more colours than toolheads: load them plate by plate
                texts = list(dict.fromkeys(p.text_colour for p in group if p.text_colour != colour))
                texts = texts[: bed.toolheads - 1]
                heads = {colour: 1} | {name: n for n, name in enumerate(texts, 2)}
            batch = [p for p in group if p.text_colour in heads]
            if not batch:  # its text colours did not fit above
                batch = [p for p in group if p.text_colour == group[0].text_colour]
                heads = {colour: 1, group[0].text_colour: 2}
            plate = scene.Plate(bed)
            for piece in batch:
                key = piece, tuple(sorted(heads.items()))
                if key not in made:
                    made[key], found = piece_object(model, piece, style, heads)
                    warnings += found
                plate.objects.append(replace(made[key]))
            left = {id(item) for item in plate.arrange()}
            placed = [p for p, item in zip(batch, plate.objects, strict=True)
                      if id(item) not in left]
            plate.objects = [item for item in plate.objects if id(item) not in left]
            if not placed:
                raise BatchError("the model does not fit on this printer's bed")
            for piece in placed:
                group.remove(piece)
            plates.append(BatchPlate(plate, placed, heads))
    return plates, list(dict.fromkeys(warnings))


def load_guide(plates: Sequence[BatchPlate], toolheads: int) -> str:
    lines = []
    for number, batch in enumerate(plates, 1):
        if toolheads == 1:
            load = f"load {batch.colour or 'any colour'} (lettering prints in the same colour)"
        else:
            load = ", ".join(f"toolhead {head} = {colour or 'your choice'}"
                             for colour, head in sorted(batch.heads.items(), key=lambda i: i[1]))
        lines.append(f"Plate {number}: {len(batch.pieces)} pieces; {load}")
    return "\n".join(lines) + "\n"


def save(plates: Sequence[BatchPlate], folder: Path) -> list[Path]:
    """One 3MF per plate, with a packing list and a load guide."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for number, batch in enumerate(plates, 1):
        label = re.sub(r"\W+", "_", batch.colour) or "plate"
        written.append(folder / f"plate_{number:02d}_{label}_{len(batch.pieces)}pcs.3mf")
        scene.export_3mf(batch.plate, written[-1])
    with (folder / "packing_list.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["name", "colour", "text_colour", "plate"])
        for number, batch in enumerate(plates, 1):
            for p in batch.pieces:
                writer.writerow([orders._cell(p.name), p.colour, p.text_colour, number])
    heads = plates[0].plate.bed.toolheads
    (folder / "load_guide.txt").write_text(load_guide(plates, heads), encoding="utf-8")
    return written
