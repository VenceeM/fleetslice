"""Mesh repair, auto-orientation and thumbnails."""

import base64
import re
import struct
import zipfile
import zlib

import numpy as np
import pytest

from fleetslice import mesh, orient, repair, scene, thumbnails


def box(x0, y0, z0, x1, y1, z1):
    v = np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], np.float32)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v[np.array(faces)]


def volume(triangles):
    t = triangles.astype(float)
    return np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6


CUBE = box(0, 0, 0, 10, 10, 10)


def test_sound_mesh_is_untouched():
    fixed = repair.repair(CUBE, {3: "4"})
    assert fixed.triangles is CUBE and fixed.paint == {3: "4"}
    assert fixed.report.watertight and fixed.report.lines() == ["No faults found"]


@pytest.mark.parametrize("broken", [
    CUBE[2:],  # a missing side
    CUBE[:, ::-1],  # inside out
    np.concatenate([CUBE[:, ::-1][:1], CUBE[1:]]),  # one face backwards
    np.concatenate([CUBE, CUBE[:3]]),  # duplicates
    np.concatenate([CUBE, CUBE[:1, [0, 0, 1]]]),  # an empty face
])
def test_faults_are_repaired(broken):
    fixed = repair.repair(broken)
    assert fixed.report.changed and fixed.report.watertight
    assert volume(fixed.triangles) == pytest.approx(1000)


def test_concave_hole_keeps_the_volume():
    # An L-shaped prism without its top: the hole has a reflex corner.
    outline = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
    faces = []
    for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1], strict=True):
        faces += [[(ax, ay, 0), (bx, by, 0), (bx, by, 5)], [(ax, ay, 0), (bx, by, 5), (ax, ay, 5)]]
    for a, b, c in [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 5)]:
        faces.append([(*outline[a], 0), (*outline[c], 0), (*outline[b], 0)])
    fixed = repair.repair(np.array(faces, np.float32))
    assert fixed.report.holes_filled == 1 and fixed.report.watertight
    assert volume(fixed.triangles) == pytest.approx(1500)


def test_cavity_stays_and_flat_sheet_is_not_closed():
    hollow = np.concatenate([CUBE, box(2, 2, 2, 8, 8, 8)[:, ::-1]])
    assert not repair.check(hollow).changed
    sheet = CUBE[:2]
    report = repair.check(sheet)
    assert not report.changed and report.open_edges == 4


def test_repaired_object_can_be_loaded_again(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    item = scene.PlateObject("cube", CUBE[2:], source=(tmp_path / "cube.stl", 0), paint={0: "4"})
    assert repair.repair_object(item).changed
    path, part = item.source
    assert np.array_equal(mesh.load(path)[part].triangles, item.triangles)
    assert item.size == (10, 10, 10) and item.paint == {0: "4"}


def test_table_is_turned_onto_its_top():
    table = np.concatenate([box(15, 15, 0, 25, 25, 20), box(0, 0, 20, 40, 40, 24)])
    plate = scene.Plate()
    item = plate.add(table)
    found = orient.auto_orient(plate, item)
    assert found.better and found.best.contact_area == pytest.approx(1600)
    assert item.size == pytest.approx((40, 40, 24))
    assert not orient.suggest(item).better and not plate.problems()


def test_png_holds_the_picture():
    data = thumbnails.png_bytes(thumbnails.render([CUBE], ["#FF0000"], 48, 32))
    assert struct.unpack(">II", data[16:24]) == (48, 32)
    rows = zlib.decompress(data[data.index(b"IDAT") + 4 : data.index(b"IEND") - 8])
    image = np.frombuffer(rows, np.uint8).reshape(32, 193)[:, 1:].reshape(32, 48, 4)
    assert image[16, 24, 3] == 255 and image[16, 24, 0] > 80 and not image[16, 24, 1:3].any()
    assert image[0, 0, 3] == 0


def test_gcode_thumbnails_only_add_comments(tmp_path):
    path = tmp_path / "a.gcode"
    original = (b"; HEADER_BLOCK_START\r\n; HEADER_BLOCK_END\r\nG28\nG1 X5 E1\n"
                b"; thumbnails = 48x48/PNG, 300x300/PNG\n")
    path.write_bytes(original)
    assert thumbnails.embed(path, [CUBE], ["#00FF00"])
    text = path.read_bytes()
    blocks = re.findall(rb"; THUMBNAIL_BLOCK_START\n.*?; THUMBNAIL_BLOCK_END\n\n", text, re.S)
    assert len(blocks) == 2
    assert text.replace(blocks[0], b"").replace(blocks[1], b"") == original
    header, *rows = blocks[0].split(b"\n")[3:-4]
    assert header.startswith(b"; thumbnail begin 48x48 ")
    encoded = b"".join(row[2:] for row in rows)
    assert len(encoded) == int(header.split()[-1])
    assert base64.b64decode(encoded).startswith(b"\x89PNG")
    assert not thumbnails.embed(path, [CUBE], ["#00FF00"])  # only once


def test_gcode_that_asks_for_none_is_left_alone(tmp_path):
    path = tmp_path / "a.gcode"
    path.write_bytes(b"G28\n")
    assert not thumbnails.embed(path, [CUBE], ["#00FF00"])
    assert path.read_bytes() == b"G28\n"


def test_package_gets_pictures_and_keeps_its_gcode(tmp_path):
    path = tmp_path / "a.gcode.3mf"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr("_rels/.rels", '<Relationships><Relationship Target="/3D/3dmodel.model" '
                         'Id="rel-1" Type="model"/></Relationships>')
        archive.writestr("Metadata/plate_1.gcode", "G28\n")
    assert thumbnails.embed(path, [CUBE], ["#00FF00"])
    with zipfile.ZipFile(path) as archive:
        assert archive.read("Metadata/plate_1.gcode") == b"G28\n"
        for name, size in thumbnails.PACKAGE_SIZES:
            assert struct.unpack(">I", archive.read(name)[16:20])[0] == size
        assert b"cover-thumbnail-small" in archive.read("_rels/.rels")
        assert b'Extension="png"' in archive.read("[Content_Types].xml")
    assert not thumbnails.embed(path, [CUBE], ["#00FF00"])


def test_a_loose_piece_of_surface_is_not_turned_over():
    # Which side of an open sheet is "out" cannot be known, wherever it sits.
    flat = box(-30, -30, -30, -20, -20, -20)[:2]
    for sheet in (flat, flat[:, ::-1]):
        assert repair.repair(sheet).report.flipped == 0


def test_auto_orient_never_leaves_a_model_without_room():
    plate = scene.Plate(scene.Bed(0, 0, 100, 100, 100))
    # A wall standing on its thin edge: lying flat is better but is 90 mm wide.
    wall = plate.add(box(0, 0, 0, 90, 4, 90), "wall")
    plate.add(box(0, 0, 0, 90, 30, 10), "block")
    assert not plate.problems()
    found = orient.auto_orient(plate, wall)
    assert found.blocked and wall.rotation == (0, 0, 0) and not plate.problems()
