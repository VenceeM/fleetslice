"""The window's logic that needs no display."""

import numpy as np

from fleetslice import gcode, presets, scene
from fleetslice.gui import advice, colouring, picking
from fleetslice.gui.document import Document


def box(size=10.0):
    v = np.array(
        [[i * size, j * size, k * size] for k in (0, 1) for j in (0, 1) for i in (0, 1)],
        np.float32,
    )
    faces = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4),
             (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return v[np.array(faces)]


def test_ray_hits_the_nearest_face_from_above():
    origin, down = np.array([3.0, 4.0, 50.0]), np.array([0.0, 0.0, -1.0])
    index, distance = picking.hit_triangle(origin, down, box())
    assert index in (2, 3)  # the top face
    assert distance == 40
    assert picking.hit_triangle(origin, -down, box()) is None
    assert list(picking.on_plane(origin, down, 10)) == [3, 4, 10]
    assert picking.on_plane(origin, np.array([1.0, 0, 0]), 10) is None


def test_undo_and_redo_restore_objects_and_selection():
    document = Document()
    with document.editing() as plate:
        item = plate.add(box(), "a")
    document.select(item)
    start = item.x
    document.move(start + 30, item.y)
    document.delete()
    assert not document.plate.objects and document.selected is None
    document.undo()
    assert document.selected.x == start + 30
    document.undo()
    assert document.selected.x == start
    document.redo()
    assert document.plate.objects[0].x == start + 30


def test_unchanged_edit_is_not_an_undo_step():
    document = Document()
    with document.editing():
        pass
    assert not document.can_undo()


def test_project_keeps_the_layout(tmp_path):
    model = tmp_path / "part.obj"
    model.write_text(
        "v 0 0 0\nv 10 0 0\nv 0 10 0\nv 0 0 10\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"
    )
    document = Document()
    (item,) = document.add_file(model, 2)
    document.duplicate()
    with document.editing():
        document.selected.rotation = (0.0, 0.0, 45.0)
        document.selected.scale = (2.0, 2.0, 2.0)
    settings = presets.Preset("p", "q", "r", ("f",), ("#000000",))
    presets.save_project(tmp_path / "x.fleetslice", document.project(settings))
    other = Document()
    assert other.open_project(presets.load_project(tmp_path / "x.fleetslice")) == []

    def layout(objects):
        return [(o.x, o.y, o.rotation, o.scale, o.toolhead) for o in objects]

    assert layout(other.plate.objects) == layout(document.plate.objects)
    model.unlink()
    assert other.open_project(presets.load_project(tmp_path / "x.fleetslice"))


def test_last_settings_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    assert presets.load_last() is None
    preset = presets.Preset("p", "q", "r", ("f",), ("#000000",), overrides={"wall_loops": "4"})
    presets.save_last(preset)
    assert presets.load_last() == preset


def test_advice_names_objects_and_reports_layout():
    plate = scene.Plate()
    tall = np.array(box() * (0.5, 0.5, 8), np.float32)
    plate.objects = [scene.PlateObject("a", tall, 50, 50), scene.PlateObject("b", tall, 50, 50)]
    found = advice.gather(plate, {}, lambda head: {}, "Textured PEI Plate")
    assert found[0].code == advice.LAYOUT
    (adhesion,) = [n for n in found if n.code == "adhesion"]
    assert adhesion.message.startswith("a, b:")


def test_colouring_and_hidden_features():
    paths = gcode.Toolpaths(
        points=np.zeros((4, 3), np.float32), kinds=["Outer wall", "Brim"], layer_ends=[2],
        time=None, grams=None, speeds=np.array([10, 20], np.float32),
        tools=np.array([0, 1], np.uint8),
    )
    by_feature = colouring.colour(paths, "feature", ["#ffffff"])
    assert list(colouring.visible(by_feature, {"Brim"}, 0, 2)) == [0]
    assert colouring.colour(paths, "speed", []).speed_range == (10, 20)
    by_tool = colouring.colour(paths, "tool", ["#ff0000", "#0000ff"])
    assert by_tool.swatches == ["#ff0000", "#0000ff"]
