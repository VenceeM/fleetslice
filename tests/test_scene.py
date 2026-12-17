import json
import zipfile

import numpy as np
import pytest

from printbridge import engine, mesh, scene

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def box(sx, sy, sz, x=0, y=0, z=0):
    v = np.array(
        [[x + i * sx, y + j * sy, z + k * sz] for k in (0, 1) for j in (0, 1) for i in (0, 1)],
        np.float32,
    )
    faces = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4),
             (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return v[np.array(faces)]


def volume(triangles):
    """Positive when the faces wind outwards."""
    t = triangles.astype(float)
    return np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6


def extent(item):
    placed = item.placed()
    return placed.min(axis=(0, 1)), placed.max(axis=(0, 1))


def test_obj_polygons_and_negative_indices(tmp_path):
    path = tmp_path / "a.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nf 1/1 2/1/1 3//1 4\nf -4 -3 -2\n")
    (part,) = mesh.load(path)
    assert part.name == "a"
    assert part.triangles.shape == (3, 3, 3)
    assert np.array_equal(part.triangles[0], part.triangles[2])


@pytest.mark.parametrize("text", ["v 0 0 0\nf 1 2 3\n", "v 0 0\nf 1 1 1\n", "hello\n"])
def test_bad_obj(tmp_path, text):
    path = tmp_path / "a.obj"
    path.write_text(text)
    with pytest.raises(mesh.MeshError):
        mesh.load(path)


def tetrahedron_object(number):
    points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    vertices = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in points)
    faces = "".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>'
        for a, b, c in [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    )
    return (f'<object id="{number}"><mesh><vertices>{vertices}</vertices>'
            f"<triangles>{faces}</triangles></mesh></object>")


def test_3mf_components_transforms_units_and_external_parts(tmp_path):
    path = tmp_path / "a.3mf"
    production = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
    main = (
        f'<model unit="centimeter" xmlns="{CORE}" xmlns:p="{production}"><resources>'
        f'{tetrahedron_object(1)}<object id="2"><components>'
        '<component objectid="1" transform="2 0 0 0 2 0 0 0 2 5 0 0"/>'
        '<component objectid="7" p:path="/3D/Objects/other.model"/>'
        "</components></object></resources><build>"
        '<item objectid="2" transform="-1 0 0 0 1 0 0 0 1 0 10 0"/>'
        '<item objectid="1" printable="0"/></build></model>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("3D/3dmodel.model", main)
        archive.writestr(
            "3D/Objects/other.model",
            f'<model xmlns="{CORE}"><resources>{tetrahedron_object(7)}</resources></model>',
        )
    (part,) = mesh.load(path)
    assert part.triangles.shape == (8, 3, 3)
    assert part.triangles.min(axis=(0, 1)).tolist() == [-70, 100, 0]
    assert part.triangles.max(axis=(0, 1)).tolist() == [0, 120, 20]
    assert volume(part.triangles) > 0  # the mirroring item did not turn faces inside out


def test_broken_3mf(tmp_path):
    path = tmp_path / "a.3mf"
    path.write_bytes(b"nonsense")
    with pytest.raises(mesh.MeshError):
        mesh.load(path)


def test_export_round_trip_keeps_places_names_and_toolheads(tmp_path):
    plate = scene.Plate()
    first = plate.add(box(20, 10, 5), 'a "quoted" <name>')
    second = plate.add(box(10, 10, 10), "b", toolhead=3)
    scene.export_3mf(plate, tmp_path / "p.3mf")
    parts = mesh.load(tmp_path / "p.3mf")
    assert [(p.name, p.toolhead) for p in parts] == [('a "quoted" <name>', 1), ("b", 3)]
    for part, item in zip(parts, (first, second), strict=True):
        assert np.allclose(part.triangles.min(axis=(0, 1)), extent(item)[0], atol=1e-4)
        assert np.allclose(part.triangles.max(axis=(0, 1)), extent(item)[1], atol=1e-4)

    again = scene.Plate()
    again.load(tmp_path / "p.3mf")
    assert [o.toolhead for o in again.objects] == [1, 3]
    assert not again.problems()


def test_bed_defaults_to_the_u1():
    machine = {"printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"],
               "printable_height": "270.05"}
    assert scene.Bed.from_machine(machine) == scene.Bed()


def test_transforms_rest_on_the_bed_and_keep_faces_outward():
    item = scene.PlateObject("a", box(10, 20, 30, 100, 100, 100), x=50, y=60)
    item.scale = (2, 1, 1)
    item.rotation = (90, 0, 90)
    low, high = extent(item)
    assert item.size == pytest.approx((30, 20, 20))
    assert low == pytest.approx([35, 50, 0])
    assert high == pytest.approx([65, 70, 20])
    item.mirror(0)
    assert volume(item.placed()) == pytest.approx(10 * 20 * 30 * 2, rel=1e-4)
    with pytest.raises(ValueError):
        item.scale = (0, 1, 1)
        item.placed()


@pytest.mark.parametrize("start", [(0, 0, 0), (30, 40, 50), (0, 90, 0)])
def test_lay_flat_puts_the_picked_face_down(start):
    item = scene.PlateObject("a", box(10, 20, 30), rotation=start)
    for face in range(12):
        item.lay_flat(item.face_normal(face))
        assert item.face_normal(face) == pytest.approx([0, 0, -1], abs=1e-5)


def test_arrange_avoids_overlap_and_reports_what_does_not_fit():
    plate = scene.Plate()
    for number in range(12):
        plate.add(box(40 + number, 30, 5), str(number), toolhead=1 + number % 2)
    plate.objects[3].x = plate.objects[2].x
    assert plate.overlaps()
    assert plate.arrange() == []
    assert not plate.problems()
    tower = plate.tower_area({"layer_height": "0.2"})
    outline = scene.PlateObject("t", box(tower.x1 - tower.x0, tower.y1 - tower.y0, 1),
                                (tower.x0 + tower.x1) / 2, (tower.y0 + tower.y1) / 2)
    assert not any(scene._collide(outline.outline(), o.outline()) for o in plate.objects)

    huge = plate.add(box(300, 10, 5), "huge")
    assert plate.arrange() == [huge]
    assert huge in plate.out_of_bounds()


def test_out_of_bounds_and_overlap_use_outlines():
    wedge = np.array([[[0, 0, 0], [20, 0, 0], [0, 20, 0]]], np.float32)
    plate = scene.Plate()
    a = scene.PlateObject("a", wedge, 100, 100)
    b = scene.PlateObject("b", wedge.copy(), 111, 111, rotation=(0, 0, 180))
    plate.objects += [a, b]
    assert plate.overlaps() == []  # bounding boxes cross, the triangles do not
    b.x = b.y = 99
    assert plate.overlaps() == [(a, b)]
    a.x = 5
    assert plate.out_of_bounds() == [a]
    b.scale = (1, 1, 1)
    tall = plate.add(box(5, 5, 280), "tall")
    assert tall in plate.out_of_bounds()


def test_duplicate_and_remove():
    plate = scene.Plate()
    first = plate.add(box(30, 30, 30), "a", toolhead=2)
    copy = plate.duplicate(first)
    assert copy.toolhead == 2 and plate.overlaps() == []
    copy.toolhead = 4
    assert first.toolhead == 2
    plate.remove(first)
    assert plate.objects == [copy]


def test_tower_only_with_several_toolheads_and_bigger_for_fine_layers():
    plate = scene.Plate()
    plate.add(box(10, 10, 10), "a")
    plate.add(box(10, 10, 10), "b")
    assert plate.tower_position({}) is None
    plate.objects[1].toolhead = 2
    assert plate.tower_position({}) == pytest.approx((15.5, 219.0))
    assert plate.tower_position({"enable_prime_tower": "0"}) is None
    coarse = plate.tower_area({"layer_height": "0.2"})
    fine = plate.tower_area({"layer_height": "0.08"})
    assert fine.x1 - fine.x0 > coarse.x1 - coarse.x0
    assert fine.y1 <= plate.bed.y1

    plate.add(box(260, 260, 2), "floor")
    with pytest.raises(ValueError):
        plate.tower_position({})


@pytest.fixture
def profiles(tmp_path):
    for kind, fields in (
        ("machine", {"name": "U1"}),
        ("process", {"name": "P", "layer_height": "0.2"}),
        ("filament", {"name": "PLA"}),
    ):
        (tmp_path / kind).mkdir()
        (tmp_path / kind / "a.json").write_text(json.dumps(fields))
    return engine.Profiles(tmp_path)


def job(plate, toolheads=4):
    return engine.Job(model=plate, machine="U1", process="P",
                      filaments=("PLA",) * toolheads, colours=("#000000",) * toolheads)


def test_plate_job_is_sliced_as_laid_out(profiles, tmp_path):
    plate = scene.Plate()
    plate.add(box(10, 10, 10), "a")
    plate.add(box(10, 10, 10), "b", toolhead=2)
    arguments = engine.slice_arguments(profiles, job(plate), tmp_path)
    assert arguments[arguments.index("--arrange") + 1] == "0"
    assert "--load-filament-ids" not in arguments
    assert arguments[-1] == str(tmp_path / "plate.3mf")
    process = json.loads((tmp_path / "process.json").read_text())
    assert process["wipe_tower_x"] == ["15.500"]


def test_unprintable_plate_is_refused(profiles, tmp_path):
    plate = scene.Plate()
    with pytest.raises(engine.EngineError, match="empty"):
        engine.slice_arguments(profiles, job(plate), tmp_path)
    item = plate.add(box(10, 10, 10), "a", toolhead=2)
    with pytest.raises(engine.EngineError, match="filament"):
        engine.slice_arguments(profiles, job(plate, 1), tmp_path)
    item.x = 1000
    with pytest.raises(engine.EngineError, match="outside"):
        engine.slice_arguments(profiles, job(plate), tmp_path)


def test_failure_reason(tmp_path):
    assert engine.failure_reason(tmp_path) is None
    (tmp_path / "result.json").write_text('{"return_code": -101, "error_string": " Conflict."}')
    assert engine.failure_reason(tmp_path) == "Conflict."
