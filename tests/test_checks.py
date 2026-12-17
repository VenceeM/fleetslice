import numpy as np

from printbridge import calibration, checks

BED = (270.0, 270.0, 270.0)
PLA = {
    "filament_type": ["PLA"],
    "textured_plate_temp": ["65"],
    "eng_plate_temp": ["0"],
    "filament_adhesiveness_category": ["100"],
}
ABS = {
    "filament_type": ["ABS"],
    "textured_plate_temp": ["90"],
    "eng_plate_temp": ["90"],
    "filament_adhesiveness_category": ["200"],
}


def box(width, depth, height, z=0.0):
    corners = np.array(
        [[x, y, zz] for x in (0, width) for y in (0, depth) for zz in (z, z + height)],
        np.float32,
    )
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    faces = [(a, b, c) for a, b, c, _ in quads] + [(a, c, d) for a, _, c, d in quads]
    return corners[np.array(faces)]


def codes(triangles, process=None):
    return {notice.code for notice in checks.check_model(triangles, BED, process or {})}


def test_a_plain_cube_is_fine():
    assert codes(box(20, 20, 20)) == set()


def test_size_and_holes():
    assert codes(box(300, 20, 20)) == {"too-large"}
    assert "not-watertight" in codes(box(20, 20, 20)[1:])


def test_floating_ledge_needs_support_unless_enabled():
    model = np.concatenate([box(20, 20, 5), box(20, 20, 5, z=15)])
    assert "overhang" in codes(model)
    assert "overhang" not in codes(model, {"enable_support": "1"})
    # An inside-out mesh gives the same answer.
    assert "overhang" in codes(model[:, ::-1])
    assert "overhang" not in codes(box(20, 20, 5)[:, ::-1])


def test_tall_thin_part_wants_a_brim():
    [notice] = checks.check_model(box(8, 8, 100), BED, {})
    assert (notice.code, notice.changes["brim_type"]) == ("adhesion", "outer_only")
    assert codes(box(8, 8, 100), {"brim_type": "outer_only"}) == set()


def test_materials():
    notices = checks.check(None, BED, {}, [PLA, ABS], "Textured PEI Plate")
    assert [notice.code for notice in notices] == ["bed-temperatures", "bonding"]
    [plate] = checks.check_materials([PLA], "Engineering Plate")
    assert plate.severity == checks.ERROR
    assert "Textured PEI Plate" in plate.suggestion
    assert checks.check_materials([PLA, PLA], "Textured PEI Plate") == []


def test_tower_is_closed():
    assert checks.open_edges(calibration.tower(4)) == (0, 0)
