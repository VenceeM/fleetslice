"""A build plate holding several objects, and its export for the slicing engine.

Coordinates are the printer's own, in mm, as they appear in the G-code. Every object rests on
the bed. Overlap tests use each object's convex outline seen from above.
"""

import math
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from xml.sax.saxutils import quoteattr

import numpy as np

from fleetslice import mesh, paint, schema
from fleetslice.paint import TOOLHEADS

GAP = 6.0  # room for brims between arranged objects
# Measured on the engine's G-code: brim and ribs reach this far around wipe_tower_x/y.
_TOWER_BEFORE, _TOWER_AFTER = 6.0, 22.0
_TOWER_SPOT = (15.0, 220.0)
_TOUCH = 1e-3


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    def corners(self) -> np.ndarray:
        return np.array([(self.x0, self.y0), (self.x1, self.y0),
                         (self.x1, self.y1), (self.x0, self.y1)])


@dataclass(frozen=True)
class Bed:
    """The print volume. The default is the Snapmaker U1."""

    x0: float = 0.5
    y0: float = 1.0
    width: float = 270.0
    depth: float = 270.0
    height: float = 270.05
    excluded: tuple[Rect, ...] = ()  # areas of the bed nothing may be placed on
    toolheads: int = TOOLHEADS  # filaments one print can use

    @classmethod
    def from_machine(cls, machine: dict) -> "Bed":
        corners = [tuple(map(float, c.split("x"))) for c in machine["printable_area"]]
        xs, ys = zip(*corners, strict=True)
        excluded = []
        area = [tuple(map(float, c.split("x"))) for c in machine.get("bed_exclude_area") or []]
        if area:
            ex, ey = zip(*area, strict=True)
            if max(ex) > min(ex) and max(ey) > min(ey):
                excluded.append(Rect(min(ex), min(ey), max(ex), max(ey)))
        single = str(machine.get("printer_model", "")).startswith("Bambu Lab")
        return cls(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys),
                   float(machine["printable_height"]), tuple(excluded),
                   1 if single else TOOLHEADS)

    @property
    def x1(self) -> float:
        return self.x0 + self.width

    @property
    def y1(self) -> float:
        return self.y0 + self.depth

    @property
    def centre(self) -> tuple[float, float]:
        return self.x0 + self.width / 2, self.y0 + self.depth / 2


def rotation_matrix(degrees: tuple[float, float, float]) -> np.ndarray:
    """Rotate about X, then Y, then Z."""
    (cx, cy, cz), (sx, sy, sz) = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    about_x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    about_y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    about_z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return about_z @ about_y @ about_x


def _angles(matrix: np.ndarray) -> tuple[float, float, float]:
    """The inverse of rotation_matrix."""
    if abs(matrix[2, 0]) > 1 - 1e-9:
        x = math.atan2(-matrix[1, 2], matrix[1, 1])
        y = math.copysign(math.pi / 2, -matrix[2, 0])
        z = 0.0
    else:
        x = math.atan2(matrix[2, 1], matrix[2, 2])
        y = math.asin(-matrix[2, 0])
        z = math.atan2(matrix[1, 0], matrix[0, 0])
    return math.degrees(x), math.degrees(y), math.degrees(z)


def _hull(points: np.ndarray) -> np.ndarray:
    """Convex outline of 2D points, anticlockwise (monotone chain)."""
    # Only the lowest and highest point of each 0.01 mm column can be on the outline,
    # which keeps the Python loop short for large meshes.
    points = points[np.lexsort((points[:, 1], points[:, 0].round(2)))]
    columns = points[:, 0].round(2)
    edge = np.r_[True, columns[1:] != columns[:-1]]
    points = points[edge | np.r_[edge[1:], True]].tolist()

    def chain(ordered):
        out: list = []
        for x, y in ordered:
            while len(out) > 1:
                (ax, ay), (bx, by) = out[-2], out[-1]
                if (bx - ax) * (y - ay) - (by - ay) * (x - ax) > 0:
                    break
                out.pop()
            out.append((x, y))
        return out[:-1]

    return np.array(chain(points) + chain(points[::-1]) or points[:1])


def _collide(a: np.ndarray, b: np.ndarray) -> bool:
    """Whether two convex outlines share area (separating axis test)."""
    if (a.max(axis=0) - b.min(axis=0) <= _TOUCH).any():
        return False
    if (b.max(axis=0) - a.min(axis=0) <= _TOUCH).any():
        return False
    for polygon in (a, b):
        edges = np.roll(polygon, -1, axis=0) - polygon
        axes = np.column_stack([-edges[:, 1], edges[:, 0]])
        axes = axes / np.maximum(np.linalg.norm(axes, axis=1, keepdims=True), 1e-12)
        first, second = a @ axes.T, b @ axes.T
        shared = np.minimum(first.max(0), second.max(0)) - np.maximum(first.min(0), second.min(0))
        if (shared[np.linalg.norm(axes, axis=1) > 0] <= _TOUCH).any():
            return False
    return True


@dataclass(eq=False)
class PlateObject:
    """One object. x and y are the middle of its bounding box on the bed."""

    name: str
    triangles: np.ndarray  # as loaded; never modified
    x: float = 0.0
    y: float = 0.0
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)  # degrees about X, Y, Z
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)  # in the model's own axes
    mirrored: tuple[bool, bool, bool] = (False, False, False)
    toolhead: int = 1
    source: tuple[Path, int] | None = None  # model file and object number, for projects
    paint: Mapping[int, str] = field(default_factory=dict)  # see the paint module
    settings: Mapping[str, str] = field(default_factory=dict)  # own process settings
    cuts: tuple = ()  # cut.Step, in the order made; triangles already reflect them
    # Painted support as (triangles it was painted on, codes): void once the mesh is replaced.
    supports: tuple | None = field(default=None, repr=False)
    _cache: tuple | None = field(default=None, repr=False)
    _adjacency: tuple | None = field(default=None, repr=False)

    def _shape(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Oriented triangles around the origin resting on z=0, their size and outline."""
        key = (tuple(self.rotation), tuple(self.scale), tuple(self.mirrored))
        if self._cache is None or self._cache[0] != key:
            if min(self.scale) <= 0:
                raise ValueError("scale must be positive; use mirrored to flip")
            flip = np.where(self.mirrored, -1.0, 1.0)
            matrix = rotation_matrix(self.rotation) @ np.diag(flip * self.scale)
            turned = self.triangles.astype(np.float64) @ matrix.T
            if flip.prod() < 0:
                turned = turned[:, ::-1]
            low, high = turned.min(axis=(0, 1)), turned.max(axis=(0, 1))
            turned -= [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]]
            turned = turned.astype(np.float32)
            outline = _hull(turned[..., :2].reshape(-1, 2).astype(np.float64))
            self._cache = key, turned, high - low, outline
        return self._cache[1:]

    @property
    def size(self) -> tuple[float, float, float]:
        return tuple(self._shape()[1].tolist())

    def placed(self) -> np.ndarray:
        """Triangles where they will print, shaped (faces, 3, xyz)."""
        return self._shape()[0] + np.array([self.x, self.y, 0], np.float32)

    def outline(self) -> np.ndarray:
        """Convex outline on the bed, shaped (points, 2)."""
        return self._shape()[2] + (self.x, self.y)

    def bounds(self) -> Rect:
        width, depth, _ = self.size
        return Rect(self.x - width / 2, self.y - depth / 2,
                    self.x + width / 2, self.y + depth / 2)

    def face_normal(self, face: int) -> np.ndarray:
        """Outward normal of a triangle of placed(), for picking the face to lay flat."""
        a, b, c = self._shape()[0][face].astype(np.float64)
        normal = np.cross(b - a, c - a)
        return normal / max(np.linalg.norm(normal), 1e-12)

    def lay_flat(self, normal: np.ndarray) -> None:
        """Turn the object so that the face with this normal (as placed) rests on the bed."""
        n = np.asarray(normal, float)
        length = np.linalg.norm(n)
        if length < 1e-9:
            return
        n = n / length
        down = np.array([0.0, 0.0, -1.0])
        axis, cosine = np.cross(n, down), float(n @ down)
        if cosine < -1 + 1e-9:  # pointing straight up
            turn = np.diag([1.0, -1.0, -1.0])
        else:
            k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
            turn = np.eye(3) + k + k @ k / (1 + cosine)
        self.rotation = _angles(turn @ rotation_matrix(self.rotation))

    def mirror(self, axis: int) -> None:
        """Toggle mirroring along the model's X (0), Y (1) or Z (2) axis."""
        self.mirrored = tuple(on != (i == axis) for i, on in enumerate(self.mirrored))


def support_enabled(process: Mapping, objects: list[PlateObject]) -> bool:
    """Whether anything prints support: all objects by default, or one by its own setting."""
    default = str(process.get("enable_support", "0"))
    if not objects:
        return default == "1"
    return any(item.settings.get("enable_support", default) == "1" for item in objects)


def used_toolheads(objects: list[PlateObject], process: Mapping) -> list[int]:
    """Toolheads that will print, counting from 1."""
    used = set().union(*(paint.used(item) for item in objects))
    if support_enabled(process, objects):
        for key in ("support_filament", "support_interface_filament"):
            if int(process.get(key, 0)):
                used.add(int(process[key]))
    return sorted(used)


@dataclass
class Plate:
    bed: Bed = field(default_factory=Bed)
    objects: list[PlateObject] = field(default_factory=list)

    # Editing

    def load(
        self, path: Path, toolhead: int = 1, parts: list | None = None
    ) -> list[PlateObject]:
        """Add everything in a model file, keeping the file's layout when it fits.

        parts limits this to some of the file's objects, as (number in the file, mesh.Part).
        """
        added = []
        for number, part in parts if parts is not None else enumerate(mesh.load(path)):
            low, high = part.triangles.min(axis=(0, 1)), part.triangles.max(axis=(0, 1))
            saved = part.toolhead if part.toolhead in range(1, TOOLHEADS + 1) else None
            added.append(PlateObject(
                part.name, part.triangles, float(low[0] + high[0]) / 2,
                float(low[1] + high[1]) / 2, toolhead=saved or toolhead,
                source=(path.resolve(), number), paint=part.paint,
                supports=(part.triangles, part.supports) if part.supports else None,
            ))
        boxes = [o.bounds() for o in added]
        shift_x = self.bed.centre[0] - (min(b.x0 for b in boxes) + max(b.x1 for b in boxes)) / 2
        shift_y = self.bed.centre[1] - (min(b.y0 for b in boxes) + max(b.y1 for b in boxes)) / 2
        for item in added:
            item.x += shift_x
            item.y += shift_y
        others = list(self.objects)
        self.objects += added
        clash = any(
            not self._inside(new) or self._on_excluded(new)
            or any(_collide(new.outline(), old.outline()) for old in others)
            for new in added
        )
        if len(added) == 1 or clash:
            self._pack(added, [o.bounds() for o in others], GAP)
        return added

    def add(self, triangles: np.ndarray, name: str = "object", toolhead: int = 1) -> PlateObject:
        item = PlateObject(name, triangles, *self.bed.centre, toolhead=toolhead)
        self._pack([item], [o.bounds() for o in self.objects], GAP)
        self.objects.append(item)
        return item

    def duplicate(self, item: PlateObject) -> PlateObject:
        copy = replace(item)
        self._pack([copy], [o.bounds() for o in self.objects], GAP)
        self.objects.append(copy)
        return copy

    def settle(self, item: PlateObject) -> None:
        """Move an object clear of the others, if there is room."""
        others = [o for o in self.objects if o is not item]
        clash = any(_collide(item.outline(), o.outline()) for o in others)
        if clash or not self._inside(item) or self._on_excluded(item):
            self._pack([item], [o.bounds() for o in others], GAP)

    def remove(self, item: PlateObject) -> None:
        self.objects.remove(item)

    def arrange(
        self, gap: float = GAP, process: Mapping | None = None
    ) -> list[PlateObject]:
        """Pack objects around the centre; return those that did not fit (left unmoved)."""
        tower = self._tower_spot(process or {}) if self._needs_tower(process or {}) else None
        return self._pack(self.objects, [tower] if tower else [], gap)

    def _pack(self, items: list[PlateObject], taken: list[Rect], gap: float) -> list[PlateObject]:
        bed, left = self.bed, []
        taken = [*taken, *bed.excluded]
        used = np.array([(r.x0, r.y0, r.x1, r.y1) for r in taken]).reshape(-1, 4)
        for item in sorted(items, key=lambda o: -o.size[0] * o.size[1]):
            width, depth, _ = item.size
            xs = np.r_[bed.centre[0] - width / 2, bed.x0, bed.x1 - width,
                       used[:, 2] + gap, used[:, 0] - gap - width]
            ys = np.r_[bed.centre[1] - depth / 2, bed.y0, bed.y1 - depth,
                       used[:, 3] + gap, used[:, 1] - gap - depth]
            x, y = (grid.ravel() for grid in np.meshgrid(xs, ys))
            free = ((x >= bed.x0 - _TOUCH) & (x + width <= bed.x1 + _TOUCH)
                    & (y >= bed.y0 - _TOUCH) & (y + depth <= bed.y1 + _TOUCH))
            for x0, y0, x1, y1 in used:
                free &= ((x + width + gap <= x0 + _TOUCH) | (x >= x1 + gap - _TOUCH)
                         | (y + depth + gap <= y0 + _TOUCH) | (y >= y1 + gap - _TOUCH))
            if not free.any():
                left.append(item)
                continue
            distance = np.hypot(x + width / 2 - bed.centre[0], y + depth / 2 - bed.centre[1])
            best = np.where(free, distance, np.inf).argmin()
            item.x, item.y = float(x[best] + width / 2), float(y[best] + depth / 2)
            used = np.vstack([used, (x[best], y[best], x[best] + width, y[best] + depth)])
        return left

    # Checks

    def _inside(self, item: PlateObject) -> bool:
        box, bed = item.bounds(), self.bed
        return (box.x0 >= bed.x0 - _TOUCH and box.y0 >= bed.y0 - _TOUCH
                and box.x1 <= bed.x1 + _TOUCH and box.y1 <= bed.y1 + _TOUCH
                and item.size[2] <= bed.height + _TOUCH)

    def _on_excluded(self, item: PlateObject) -> bool:
        outline = item.outline()
        return any(_collide(area.corners(), outline) for area in self.bed.excluded)

    def used_toolheads(self, process: Mapping) -> list[int]:
        """Toolheads that will print on this printer."""
        if self.bed.toolheads == 1:
            return [1]
        return used_toolheads(self.objects, process)

    def out_of_bounds(self) -> list[PlateObject]:
        return [o for o in self.objects if not self._inside(o)]

    def overlaps(self) -> list[tuple[PlateObject, PlateObject]]:
        outlines = [o.outline() for o in self.objects]
        return [
            (a, self.objects[j])
            for i, a in enumerate(self.objects)
            for j in range(i + 1, len(self.objects))
            if _collide(outlines[i], outlines[j])
        ]

    def problems(self) -> list[str]:
        """Reasons the plate cannot be sliced as it is; empty when it can."""
        if not self.objects:
            return ["The plate is empty"]
        found = [f"{o.name} is outside the print volume" for o in self.out_of_bounds()]
        found += [f"{o.name} is on the area of the bed this printer keeps clear"
                  for o in self.objects if self._on_excluded(o)]
        found += [f"{a.name} overlaps {b.name}" for a, b in self.overlaps()]
        found += [f"{o.name} has no toolhead {o.toolhead}" for o in self.objects
                  if o.toolhead not in range(1, TOOLHEADS + 1)]
        return found

    # Prime tower

    def _needs_tower(self, process: Mapping) -> bool:
        used = self.used_toolheads(process)
        return len(used) > 1 and process.get("enable_prime_tower", "1") == "1"

    def _tower_side(self, process: Mapping) -> float:
        """Upper estimate of the tower's side: finer layers need a larger footprint."""
        purge = float(process.get("prime_volume", 45)) * (TOOLHEADS - 1) * 1.2
        side = math.sqrt(purge / float(process.get("layer_height", 0.2)))
        return max(float(process.get("prime_tower_width", 30)), side)

    def _tower_spot(self, process: Mapping) -> Rect:
        """The area to keep for the tower when arranging: the printer's usual back left."""
        size = _TOWER_BEFORE + self._tower_side(process) + _TOWER_AFTER
        x0 = min(self.bed.x0 + _TOWER_SPOT[0] - _TOWER_BEFORE, self.bed.x1 - size)
        y0 = min(self.bed.y0 + _TOWER_SPOT[1] - _TOWER_BEFORE, self.bed.y1 - size)
        return Rect(x0, y0, x0 + size, y0 + size)

    def tower_area(self, process: Mapping) -> Rect | None:
        """Where the prime tower will go, or None if none is printed.

        process is the resolved process profile. Raises ValueError if there is no room.
        """
        if not self._needs_tower(process):
            return None
        spot, bed = self._tower_spot(process), self.bed
        size = spot.x1 - spot.x0
        outlines = [o.outline() for o in self.objects]
        steps_x = [spot.x0, *np.arange(bed.x0, bed.x1 - size, 5), bed.x1 - size]
        steps_y = [spot.y0, *np.arange(bed.y0, bed.y1 - size, 5), bed.y1 - size]
        candidates = sorted(
            ((float(x), float(y)) for x in steps_x for y in steps_y),
            key=lambda p: math.dist(p, (spot.x0, spot.y0)),
        )
        for x, y in candidates:
            area = Rect(x, y, x + size, y + size)
            if not any(_collide(area.corners(), outline) for outline in outlines):
                return area
        raise ValueError("No room for the prime tower. Move objects apart or auto-arrange.")

    def tower_position(self, process: Mapping) -> tuple[float, float] | None:
        """The wipe_tower_x and wipe_tower_y to slice with."""
        area = self.tower_area(process)
        return area and (area.x0 + _TOWER_BEFORE, area.y0 + _TOWER_BEFORE)


# Export

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" '
    'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'
)
_RELATIONSHIPS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
)


def export_3mf(plate: Plate, path: Path) -> None:
    """Write the placed objects with their toolheads and painting.

    The engine keeps these positions when run with --arrange 0. 3MF rather than STL: the engine
    misreads some binary STL files as text, and STL cannot carry a toolhead.
    """
    objects, items, settings = [], [], []
    for number, item in enumerate(plate.objects, 1):
        corners = item.placed().reshape(-1, 3) + np.float32(0)  # turns -0.0 into 0.0
        _, first, index = np.unique(
            corners.view(np.dtype((np.void, 12))).ravel(),
            return_index=True, return_inverse=True,
        )
        vertices = "".join(
            f'<vertex x="{x:.9g}" y="{y:.9g}" z="{z:.9g}"/>' for x, y, z in corners[first].tolist()
        )
        codes = item.paint
        if sum(item.mirrored) % 2:  # placed() reversed each triangle to keep it facing out
            codes = {face: paint.mirrored_code(code) for face, code in codes.items()}
        held = {}
        if item.supports and item.supports[0] is item.triangles:
            held = item.supports[1]
            if sum(item.mirrored) % 2:
                held = {face: paint.mirrored_code(code) for face, code in held.items()}
        faces = "".join(
            f'<triangle v1="{a}" v2="{b}" v3="{c}"'
            + (f' paint_supports="{held[face]}"' if face in held else "")
            + (f' paint_color="{codes[face]}"/>' if face in codes else "/>")
            for face, (a, b, c) in enumerate(index.reshape(-1, 3).tolist())
        )
        objects.append(
            f'<object id="{number}" type="model"><mesh><vertices>{vertices}</vertices>'
            f"<triangles>{faces}</triangles></mesh></object>"
        )
        items.append(f'<item objectid="{number}"/>')
        own = "".join(
            f'<metadata key={quoteattr(key)} value={quoteattr(value)}/>'
            for key, value in schema.object_values(item.settings).items()
        )
        settings.append(
            f'<object id="{number}"><metadata key="name" value={quoteattr(item.name)}/>'
            f'<metadata key="extruder" value="{item.toolhead}"/>{own}</object>'
        )
    # No Application metadata: claiming to be an Orca project crashes the engine.
    model = (
        '<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f"<resources>{''.join(objects)}</resources><build>{''.join(items)}</build></model>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _RELATIONSHIPS)
        archive.writestr("3D/3dmodel.model", model)
        archive.writestr(
            "Metadata/model_settings.config",
            f'<?xml version="1.0" encoding="UTF-8"?><config>{"".join(settings)}</config>',
        )
