"""The printers' 3D models, built from rounded solids after the makers' product pictures.

Proportions are by eye: these show how each machine looks and moves, they are not its CAD.
Coordinates are those of simulation: the bed's corner at x = y = 0, the nozzle tip at z = 0.
"""

from dataclasses import dataclass

import numpy as np

Colour = tuple[float, float, float]
WHITE: Colour = (0.90, 0.90, 0.92)
SILVER: Colour = (0.66, 0.68, 0.72)
GRAPHITE: Colour = (0.20, 0.21, 0.24)
BLACK: Colour = (0.09, 0.09, 0.11)
PEI: Colour = (0.62, 0.50, 0.24)
TEXTURE = "texture"  # a group of the bed that is drawn speckled, like a textured plate
BRASS: Colour = (0.86, 0.66, 0.22)
SCREEN: Colour = (0.07, 0.11, 0.20)
BLUE: Colour = (0.16, 0.40, 0.90)
GLASS: Colour = (0.55, 0.70, 0.80)
TUBE: Colour = (0.80, 0.82, 0.90)


@dataclass(frozen=True)
class Part:
    triangles: np.ndarray  # (faces, 3 corners, xyz)
    colour: Colour
    group: str  # which assembly moves it: static, shell, bed, gantry, head or dock<n>
    alpha: float = 1.0


def _outward(triangles: np.ndarray) -> np.ndarray:
    """Turn every face of a convex solid to face away from its middle."""
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    normal = np.cross(b - a, c - a)
    inward = (normal * (triangles.mean(axis=1) - triangles.mean(axis=(0, 1)))).sum(axis=1) < 0
    triangles = triangles.copy()
    triangles[inward] = triangles[inward][:, ::-1]
    return triangles


def _prism(outline: np.ndarray, axis: int, low: float, high: float) -> np.ndarray:
    """A convex 2D outline pushed along x (0), y (1) or z (2)."""
    others = [i for i in range(3) if i != axis]

    def lift(value: float) -> np.ndarray:
        points = np.zeros((len(outline), 3), np.float32)
        points[:, others] = outline
        points[:, axis] = value
        return points

    a, b = lift(low), lift(high)
    faces = []
    for i in range(len(outline)):
        j = (i + 1) % len(outline)
        faces += [(a[i], a[j], b[j]), (a[i], b[j], b[i])]
    for i in range(1, len(outline) - 1):
        faces += [(a[0], a[i], a[i + 1]), (b[0], b[i], b[i + 1])]
    return _outward(np.array(faces, np.float32))


def block(
    low: tuple, high: tuple, colour: Colour, group: str, radius: float = 0.0, axis: int = 2,
    alpha: float = 1.0,
) -> Part:
    """A box from low to high, its edges along `axis` rounded by radius."""
    others = [i for i in range(3) if i != axis]
    (u0, v0), (u1, v1) = [low[i] for i in others], [high[i] for i in others]
    radius = min(radius, (u1 - u0) / 2, (v1 - v0) / 2)
    if radius > 0:
        corners = ((u1, v1, 0), (u0, v1, 90), (u0, v0, 180), (u1, v0, 270))
        outline = []
        for u, v, start in corners:
            cu = u - radius if u == u1 else u + radius
            cv = v - radius if v == v1 else v + radius
            for angle in np.radians(np.linspace(start, start + 90, 6)):
                outline.append((cu + radius * np.cos(angle), cv + radius * np.sin(angle)))
    else:
        outline = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    return Part(_prism(np.array(outline), axis, low[axis], high[axis]), colour, group, alpha)


def cylinder(
    centre: tuple, radius: float, length: float, colour: Colour, group: str, axis: int = 2,
    sides: int = 28,
) -> Part:
    others = [i for i in range(3) if i != axis]
    angles = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    outline = np.column_stack([np.cos(angles), np.sin(angles)]) * radius
    outline += [centre[i] for i in others]
    low = centre[axis] - length / 2
    return Part(_prism(outline, axis, low, low + length), colour, group)


def bezier(*points: tuple, steps: int = 24) -> np.ndarray:
    """A smooth curve from the first point to the last, pulled towards the two between."""
    p0, p1, p2, p3 = (np.array(p, np.float32) for p in points)
    t = np.linspace(0, 1, steps, dtype=np.float32)[:, None]
    u = 1 - t
    return u**3 * p0 + 3 * u**2 * t * p1 + 3 * u * t**2 * p2 + t**3 * p3


def tube(path: np.ndarray, radius: float, sides: int = 8) -> np.ndarray:
    """Triangles of a round hose along a path."""
    along = np.gradient(path, axis=0)
    along /= np.maximum(np.linalg.norm(along, axis=1, keepdims=True), 1e-9)
    helper = np.where(np.abs(along[:, 2:]) < 0.9, (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
    side = np.cross(along, helper)
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    up = np.cross(along, side)
    angles = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    rings = path[:, None] + radius * (
        np.cos(angles)[None, :, None] * side[:, None]
        + np.sin(angles)[None, :, None] * up[:, None]
    )
    a, b = rings[:-1], rings[1:]
    a2, b2 = np.roll(a, -1, axis=1), np.roll(b, -1, axis=1)
    faces = np.concatenate([np.stack([a, a2, b2], axis=2), np.stack([a, b2, b], axis=2)])
    return faces.reshape(-1, 3, 3).astype(np.float32)


def spool(centre: tuple, colour: Colour, group: str) -> list[Part]:
    """A spool on an axle that runs along x."""
    x, y, z = centre
    found = [cylinder(centre, 62, 34, colour, group, axis=0)]
    for side in (-20, 20):
        found.append(cylinder((x + side, y, z), 78, 5, GRAPHITE, group, axis=0))
    found.append(cylinder(centre, 22, 52, SILVER, group, axis=0))
    return found


def toolhead(x: float, y: float, group: str, accent: Colour) -> list[Part]:
    """A print head with its nozzle tip at x, y, 0."""
    return [
        cylinder((x, y, 1.5), 1.4, 3, BRASS, group),
        cylinder((x, y, 4), 3.5, 3, BRASS, group),
        block((x - 9, y - 9, 5), (x + 9, y + 9, 14), SILVER, group, 2),
        block((x - 22, y - 18, 14), (x + 22, y + 18, 78), BLACK, group, 7),
        cylinder((x, y - 19, 36), 15, 4, GRAPHITE, group, axis=1),
        cylinder((x, y - 21, 36), 6, 3, SILVER, group, axis=1),
        block((x - 16, y - 20, 58), (x + 16, y - 17, 66), accent, group, 2, axis=1),
        cylinder((x, y, 82), 6, 10, SILVER, group),
    ]


def screen(low: tuple, high: tuple, group: str) -> list[Part]:
    """A touch screen facing the front: the glass, then a few things shown on it."""
    (x0, y, z0), (x1, _, z1) = low, high
    w, h = x1 - x0, z1 - z0
    found = [block((x0, y - 3, z0), (x1, y, z1), BLACK, group, 4, axis=1),
             block((x0 + 4, y - 4, z0 + 4), (x1 - 4, y - 3, z1 - 4), SCREEN, group)]
    for i, colour in enumerate((BLUE, WHITE, BRASS)):
        a = x0 + w * (0.16 + 0.25 * i)
        found.append(block((a, y - 5, z0 + h * 0.45), (a + w * 0.16, y - 4, z0 + h * 0.75),
                           colour, group, 2, axis=1))
    found.append(block((x0 + w * 0.3, y - 5, z0 + h * 0.18), (x1 - w * 0.3, y - 4, z0 + h * 0.3),
                       BLUE, group, 2, axis=1))
    return found


def bed(w: float, d: float) -> list[Part]:
    found = [
        block((-6, -10, -9), (w + 6, d + 6, -3), GRAPHITE, "bed", 8),
        block((-2, -2, -3), (w + 2, d + 2, -0.1), PEI, "bed", 6),
        block((w / 2 - 30, -20, -3), (w / 2 + 30, -2, -0.6), PEI, "bed", 6),  # pull tab
    ]
    xs, ys = np.linspace(0, w, int(w / 1.2)), np.linspace(0, d, int(d / 1.2))
    faces = []
    for x0, x1 in zip(xs, xs[1:], strict=False):
        for y0, y1 in zip(ys, ys[1:], strict=False):
            a, b, c, e = (x0, y0, -0.05), (x1, y0, -0.05), (x1, y1, -0.05), (x0, y1, -0.05)
            faces += [(a, b, c), (a, c, e)]
    found.append(Part(np.array(faces, np.float32), PEI, TEXTURE))
    for x in (8, w - 8):
        for y in (8, d - 8):
            found.append(cylinder((x, y, -13), 7, 8, SILVER, "bed"))
    return found


def enclosed(w: float, d: float, h: float, heads: int, colours: list[Colour],
             shell: Colour) -> list[Part]:
    """A CoreXY machine in a case with a glass door; with docked toolheads when heads > 1."""
    left, right = -82.0, w + 82.0
    front, back = -78.0, d + 92.0
    floor, top = -h - 110.0, 52.0
    found = bed(w, d)
    add = found.append
    # The case: rounded corner posts, side and back walls, and a frame around the door.
    for x in (left, right - 30):
        for y in (front, back - 30):
            add(block((x, y, floor), (x + 30, y + 30, top), shell, "shell", 14))
    for x in (left, right - 10):
        add(block((x, front + 20, floor), (x + 10, back - 20, top), shell, "shell"))
    add(block((left + 20, back - 10, floor), (right - 20, back, top), shell, "shell"))
    for low, high in ((floor, floor + 62), (top - 58, top)):
        add(block((left + 24, front, low), (right - 24, front + 9, high), shell, "shell"))
    door_low, door_high = floor + 66, top - 62
    for x in (left + 30, right - 42):
        add(block((x, front - 3, door_low), (x + 12, front + 3, door_high), BLACK, "shell"))
    for z in (door_low, door_high - 12):
        add(block((left + 42, front - 3, z), (right - 42, front + 3, z + 12), BLACK, "shell"))
    add(block((left + 42, front - 1, door_low + 12), (right - 42, front, door_high - 12), GLASS,
              "shell", alpha=0.12))
    add(block((right - 56, front - 9, -h / 2 - 45), (right - 44, front - 3, -h / 2 + 15), BLACK,
              "shell", 5, axis=1))  # handle
    found += screen((right - 122, front, top - 52), (right - 40, front, top - 4), "shell")
    add(block((left, front, floor - 12), (right, back, floor), GRAPHITE, "static", 14))
    for x in (left + 25, right - 25):
        for y in (front + 25, back - 25):
            add(cylinder((x, y, floor - 18), 13, 12, BLACK, "static"))
    # Motion: Y rails, the X gantry that rides them, and the Z screws and rods.
    for x in (-42.0, w + 42.0):
        add(cylinder((x, (front + back) / 2, 40), 5, back - front - 40, SILVER, "static", axis=1))
    for x in (-42.0, w + 42.0):
        add(block((x - 12, -2, 30), (x + 12, 32, 52), BLACK, "gantry", 4))
    for z in (36.0, 58.0):
        add(cylinder((w / 2, 24, z), 4.5, w + 84, SILVER, "gantry", axis=0))
    add(block((-34, 27, 32), (w + 34, 33, 40), BLACK, "gantry"))  # belt
    for x in (w * 0.22, w * 0.78):
        add(cylinder((x, d + 45, (floor + top - 30) / 2), 5, top - floor - 30, SILVER, "static"))
    add(cylinder((w / 2, d + 58, (floor + 20) / 2), 4, -floor - 20, GRAPHITE, "static"))
    add(block((w * 0.15, d + 4, -24), (w * 0.85, d + 56, -10), SILVER, "bed", 6))  # carrier
    accent = BRASS if heads > 1 else SILVER
    found += toolhead(0.0, 0.0, "head", accent)
    if heads > 1:
        add(block((-44, back - 36, 24), (w + 44, back - 26, 34), SILVER, "static", 3))
        for i in range(heads):
            x = dock_x(w, heads, i)
            found += toolhead(x, back - 62, f"dock{i}", colours[i % len(colours)])
            add(block((x - 14, back - 40, 30), (x + 14, back - 12, 72), GRAPHITE, "static", 5))
            # Spools hang two a side; each feeds a head through a tube looping over the top.
            side = left - 30 if i < 2 else right + 30
            y, z = d * 0.28 + (i % 2) * d * 0.62, -h * (0.22 + 0.42 * (i % 2))
            found += spool((side, y, z), colours[i % len(colours)], "shell")
            inner = left - 4 if i < 2 else right + 4
            add(cylinder(((side + inner) / 2, y, z), 14, abs(side - inner), WHITE, "shell",
                         axis=0))
            feed = bezier((x - 6, back - 16, top + 4), (x - 12, back - 2, top + 250),
                          (x + 14, back - 70, top + 250), (x, back - 62, 88))
            add(Part(tube(feed, 2.6), TUBE, "static"))
    else:
        found += spool((right + 30, d / 2, -h * 0.35), colours[0], "shell")
    return found


def dock_x(width: float, heads: int, index: int) -> float:
    return 36.0 + index * (width - 72.0) / max(heads - 1, 1)


def bedslinger(w: float, d: float, h: float, colour: Colour, posts: int) -> list[Part]:
    """An open machine whose bed slides front to back under an arm on one post, or two."""
    middle = d / 2
    found = bed(w, d)
    add = found.append
    deck = -62.0
    # The base: a rail down the middle and a cross foot carrying the posts and the screen.
    add(block((w / 2 - 46, -d * 0.58, deck - 40), (w / 2 + 46, d * 1.55, deck), WHITE,
              "static", 12))
    left, right = -82.0, (w + 72.0 if posts == 2 else w * 0.92)
    add(block((left, middle - 28, deck - 40), (right, middle + 72, deck), WHITE, "static", 18))
    for x in (w / 2 - 20, w / 2 + 14):
        add(block((x, -d * 0.55, deck), (x + 6, d * 1.5, deck + 7), SILVER, "static"))
    add(block((w / 2 - 34, -d * 0.58 - 10, deck - 36), (w / 2 + 34, -d * 0.58, deck - 6), BLACK,
              "static", 6, axis=1))
    found += screen((left + 8, middle - 28, deck - 38), (left + 74, middle - 28, deck - 2),
                    "static")
    for x in (left + 16, right - 16):
        for y in (middle - 14, middle + 58):
            add(cylinder((x, y, deck - 46), 10, 12, BLACK, "static"))
    add(block((w / 2 - 55, middle - 45, deck + 8), (w / 2 + 55, middle + 45, -16), BLACK, "bed",
              8))  # carriage
    columns = [left + 6] + ([w + 24.0] if posts == 2 else [])
    for x in columns:
        add(block((x, middle + 24, deck), (x + 48, middle + 68, h + 82), WHITE, "static", 12))
        add(block((x + 18, middle + 22, deck + 22), (x + 30, middle + 25, h + 60), SILVER,
                  "static"))
        add(block((x - 2, middle + 22, h + 82), (x + 50, middle + 70, h + 96), GRAPHITE,
                  "static", 10))
        add(block((x - 4, middle + 12, 26), (x + 52, middle + 32, 78), GRAPHITE, "gantry", 6))
    end = w + 72.0 if posts == 2 else w + 34.0
    add(block((left + 40, middle + 20, 30), (end, middle + 46, 72), SILVER, "gantry", 8, axis=0))
    add(block((left + 56, middle + 17, 46), (end - 8, middle + 21, 56), BLACK, "gantry"))  # rail
    if posts == 1:
        add(block((end, middle + 16, 26), (end + 18, middle + 50, 76), GRAPHITE, "gantry", 6,
                  axis=0))
    # The head, in front of the arm, with its big white cover.
    add(cylinder((0, middle, 1.5), 1.4, 3, BRASS, "head"))
    add(cylinder((0, middle, 4), 3.5, 3, BRASS, "head"))
    add(block((-9, middle - 9, 5), (9, middle + 9, 14), SILVER, "head", 2))
    add(block((-26, middle - 19, 14), (26, middle + 18, 84), WHITE, "head", 12, axis=1))
    add(cylinder((0, middle - 21, 42), 18, 5, BLACK, "head", axis=1))
    add(cylinder((0, middle - 24, 42), 8, 3, SILVER, "head", axis=1))
    add(block((-18, middle - 22, 68), (18, middle - 19, 78), GRAPHITE, "head", 3, axis=1))
    # The spool stands off the first post.
    centre = (left - 44, middle + 46, h * 0.55)
    found += spool(centre, colour, "static")
    add(cylinder((left - 14, middle + 46, h * 0.55), 9, 56, GRAPHITE, "static", axis=0))
    return found


def hoses(
    motion: str, w: float, d: float, h: float, head: tuple, tool: int, heads: int
) -> list[tuple[np.ndarray, Colour]]:
    """The tube and cable that follow the moving head. head is where its nozzle is."""
    x, y, z = head
    top = (x, y, z + 88)
    if motion == "bedslinger":
        start = (-52.0, d / 2 + 46, h + 96)
        lift = max(h + 130, z + 190)
        path = bezier(start, (start[0] + 10, start[1], lift), (x, y, lift), (x, y, z + 84))
        return [(tube(path, 3.2), BLACK)]
    back = d + 92.0
    if heads > 1:
        x0 = dock_x(w, heads, tool)
        path = bezier((x0 - 6, back - 16, 56), (x0, back - 4, 320), (x, y + 40, 300), top)
    else:
        path = bezier((w / 2, back - 12, 56), (w / 2, back - 20, 230), (x, y + 40, 220), top)
    return [(tube(path, 2.8), TUBE)]
