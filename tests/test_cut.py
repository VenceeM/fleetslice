import math
import random

import numpy as np
import pytest

from fleetslice import checks, cut, paint, presets, scene
from fleetslice.gui.document import Document


def prism(outline, low, high):
    """A closed upright solid over an outline that is star shaped around its middle."""
    cx, cy = (sum(point[i] for point in outline) / len(outline) for i in (0, 1))
    faces = []
    for a, b in zip(outline, outline[1:] + outline[:1], strict=True):
        faces += [
            ((*a, low), (*b, low), (*b, high)), ((*a, low), (*b, high), (*a, high)),
            ((cx, cy, low), (*b, low), (*a, low)), ((cx, cy, high), (*a, high), (*b, high)),
        ]
    return np.array(faces, np.float32)


def circle(x, y, radius, sides, turn=0.0, star=1.0):
    return [
        (x + radius * (star if i % 2 else 1) * math.cos(turn + i * math.tau / sides),
         y + radius * (star if i % 2 else 1) * math.sin(turn + i * math.tau / sides))
        for i in range(sides)
    ]


def hollow(seed):
    """A block with a grid of enclosed holes: cut outlines with many straight rows."""
    pick = random.Random(seed)
    shells = [prism([(0, 0), (100, 0), (100, 100), (0, 100)], 0, 20)]
    count = pick.randint(1, 5)
    cell = 90 / count
    for i in range(count):
        for j in range(count):
            sides = pick.choice([3, 4, 5, 16])
            outline = circle(
                5 + cell * (i + 0.5), 5 + cell * (j + 0.5), cell * pick.uniform(0.2, 0.45),
                sides, math.pi / 4 if sides == 4 else 0, 0.4 if sides == 16 else 1,
            )
            shells.append(prism(outline, 3, 17)[:, ::-1])
    return np.concatenate(shells)


def volume(triangles):
    t = np.asarray(triangles, np.float64)
    t = t - t.reshape(-1, 3).mean(axis=0)
    return float(np.einsum("ij,ij->", t[:, 0], np.cross(t[:, 1], t[:, 2]))) / 6


def assert_clean(item, parts):
    for part in parts:
        assert checks.open_edges(part.triangles) == (0, 0)
        assert volume(part.triangles) > 0
    total = sum(volume(part.triangles) for part in parts)
    assert total == pytest.approx(volume(item.placed()), rel=1e-3)


@pytest.mark.parametrize("seed", range(12))
def test_cuts_are_closed_and_lose_no_volume(seed):
    pick = random.Random(seed + 100)
    turn = (0.0, 0.0, pick.choice([0.0, pick.uniform(0, 360)]))
    item = scene.PlateObject("h", hollow(seed), 135, 135, rotation=turn)
    for axis in (0, 1, 2):
        distance = item.size[axis] * (0.5 if seed % 3 else pick.uniform(0.05, 0.95))
        made, _ = cut.parts(item, axis, distance)
        assert_clean(item, made)


def test_a_turned_and_mirrored_cylinder_can_be_cut_twice():
    item = scene.PlateObject(
        "c", prism(circle(0, 0, 10, 48), 0, 40), 135, 135,
        rotation=(30, 40, 50), mirrored=(True, False, False),
    )
    made, _ = cut.parts(item, 2, item.size[2] / 2)
    assert_clean(item, made)
    again, _ = cut.parts(made[1], 0, made[1].size[0] / 2)
    assert_clean(made[1], again)
    assert np.array_equal(cut.replay(item.triangles, again[0].cuts), again[0].triangles)


def test_cutting_outside_or_an_open_mesh_is_refused():
    item = scene.PlateObject("c", prism(circle(0, 0, 10, 12), 0, 10), 135, 135)
    for distance in (-1, 0, 10, 50):
        with pytest.raises(cut.CutError):
            cut.parts(item, 2, distance)
    broken = scene.PlateObject("b", item.triangles[1:], 135, 135)
    with pytest.raises(cut.CutError):
        cut.parts(broken, 2, 5)


def test_a_cut_is_undoable_keeps_paint_and_survives_a_project(tmp_path):
    faces = prism([(0, 0), (20, 0), (20, 20), (0, 20)], 0, 20)
    model = tmp_path / "block.stl"
    lines = ["solid s"]
    for face in faces.tolist():
        lines += ["facet normal 0 0 0", "outer loop"]
        lines += [f"vertex {x} {y} {z}" for x, y, z in face]
        lines += ["endloop", "endfacet"]
    model.write_text("\n".join([*lines, "endsolid s"]))
    document = Document()
    (item,) = document.add_file(model)
    paint.paint_faces(item, range(len(item.triangles)), 2)
    document.set_settings(item, {"wall_loops": "4"})
    assert document.cut(item, 2, 10.0, cut.BOTH) == 0
    bottom, top = document.plate.objects
    assert (bottom.name, top.name) == ("block (bottom)", "block (top)")
    assert top.settings == {"wall_loops": "4"} and set(top.paint.values()) == {"8"}
    assert not document.plate.overlaps()
    settings = presets.Preset("p", "q", "r", ("f",), ("#000000",))
    presets.save_project(tmp_path / "x.fleetslice", document.project(settings))
    other = Document()
    assert other.open_project(presets.load_project(tmp_path / "x.fleetslice")) == []
    for mine, loaded in zip(document.plate.objects, other.plate.objects, strict=True):
        assert np.array_equal(mine.triangles, loaded.triangles)
        assert mine.paint == loaded.paint and (mine.x, mine.y) == (loaded.x, loaded.y)
    document.undo()
    assert [o.name for o in document.plate.objects] == ["block"]
    document.redo()
    assert len(document.plate.objects) == 2
