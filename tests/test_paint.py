import json
import subprocess
import zipfile

import numpy as np
import pytest
from test_scene import box

from fleetslice import engine, gcode, mesh, paint, presets, scene


def painted_area(item, head):
    triangles, heads, _ = paint.leaves(item)
    t = triangles[heads == head].astype(float)
    return np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2


def face_towards(item, direction):
    return next(f for f in range(len(item.triangles))
                if item.face_normal(f) @ direction > 0.99)


def test_codes_match_the_engine():
    # Child order and positions were measured on G-code sliced by Snapmaker Orca 2.4.2.
    item = scene.PlateObject("a", np.array([[[0, 0, 0], [60, 0, 0], [0, 60, 0]]], np.float32))
    for code, centre in (("80003", (10, 10)), ("08003", (40, 10)), ("00803", (10, 40)),
                         ("00083", (20, 20)), ("801", (30, 10)), ("085", (20, 10))):
        item.paint = {0: code}
        triangles, heads, faces = paint.leaves(item)
        found = (triangles[heads == 2][0].mean(axis=0) - item.placed().min(axis=(0, 1)))[:2]
        assert found == pytest.approx(centre), code
        assert set(faces) == {0}


@pytest.mark.parametrize("code", ["4", "8", "0C", "1C", "48083", "0C1C5", "8002", "0C1C82",
                                  "0C1C548A"])
def test_normalise_and_mirror_keep_every_colour_in_place(code):
    triangle = np.array([(0, 0, 0), (60, 0, 0), (0, 60, 0)], float)
    random = np.random.default_rng(1)
    weights = random.dirichlet((1, 1, 1), 200)

    def colours(text, corners):
        leaves = list(paint._leaves(paint._decode(text), corners))
        found = []
        for point in weights @ triangle:
            for leaf, state in leaves:
                solve = np.linalg.solve(np.vstack([leaf[:, :2].T, [1, 1, 1]]), [*point[:2], 1])
                if solve.min() >= -1e-9:
                    found.append(state)
                    break
        return found

    plain = colours(code, triangle)
    assert len(plain) == 200
    assert colours(paint.normalise(code), triangle) == plain
    assert colours(paint.mirrored_code(code), triangle[::-1]) == plain


@pytest.mark.parametrize("code", ["", "3", "G", "44", "000F", "3" * 100])
def test_bad_codes(code):
    with pytest.raises(ValueError):
        paint.normalise(code)


def test_brush_subdivides_and_stays_on_the_picked_side():
    plate = scene.Plate()
    item = plate.add(box(60, 60, 1), "a")
    top = face_towards(item, (0, 0, 1))
    point = np.array([item.x, item.y, 1])
    assert paint.brush(item, top, point, 8, 2, detail=0.5)
    assert painted_area(item, 2) == pytest.approx(np.pi * 8**2, rel=0.05)
    bottom = [f for f in range(12) if item.face_normal(f)[2] < -0.99]
    assert not set(bottom) & set(item.paint)
    assert paint.used(item) == {1, 2}
    assert not paint.brush(item, top, point, 8, 2, detail=0.5)
    assert paint.brush(item, top, point, 9, 0)
    assert item.paint == {}
    with pytest.raises(ValueError):
        paint.brush(item, top, point, 0, 2)
    with pytest.raises(ValueError):
        paint.brush(item, top, point, 1, 5)


def test_fill_height_clear_and_used_toolheads():
    plate = scene.Plate()
    item = plate.add(box(20, 20, 20), "a", toolhead=2)
    assert paint.fill(item, face_towards(item, (0, 0, 1)), 3, angle=30)
    assert painted_area(item, 3) == pytest.approx(400)
    paint.fill(item, 0, 3, angle=95)
    assert painted_area(item, 3) == pytest.approx(6 * 400)
    assert scene.used_toolheads(plate.objects, {}) == [3]
    paint.clear(item)
    paint.paint_height(item, 5, 10, 4)
    assert painted_area(item, 4) == pytest.approx(4 * 20 * 5, rel=0.05)
    assert scene.used_toolheads(plate.objects, {}) == [2, 4]
    assert plate.tower_position({}) is not None


def test_paint_survives_transforms_duplicate_export_and_project(tmp_path):
    plate = scene.Plate()
    model = tmp_path / "m.3mf"
    scene.export_3mf(scene.Plate(objects=[scene.PlateObject("a", box(20, 30, 5), 100, 100)]),
                     model)
    (item,) = plate.load(model)
    paint.brush(item, face_towards(item, (0, 0, 1)), [item.x - 5, item.y, 5], 4, 3)
    area = painted_area(item, 3)
    item.mirror(0)
    item.rotation = (0, 0, 33)
    assert painted_area(item, 3) == pytest.approx(area, rel=1e-4)
    normals = paint.leaves(item)[0]
    assert np.einsum("ij,ij->i", normals[:, 0], np.cross(normals[:, 1], normals[:, 2])).sum() > 0

    copy = plate.duplicate(item)
    paint.clear(copy)
    assert item.paint

    scene.export_3mf(plate, tmp_path / "out.3mf")
    first, second = mesh.load(tmp_path / "out.3mf")
    assert not second.paint
    again = scene.PlateObject("b", first.triangles, item.x, item.y, paint=first.paint)
    triangles, heads, _ = paint.leaves(again)
    ours, our_heads, _ = paint.leaves(item)
    centres = ours[our_heads == 3].mean(axis=1)
    assert painted_area(again, 3) == pytest.approx(area, rel=1e-4)
    assert np.allclose(np.sort(centres, axis=0),
                       np.sort(triangles[heads == 3].mean(axis=1), axis=0), atol=1e-3)

    placement = presets.Placement(0, 0, "a", item.x, item.y, toolhead=1, paint=item.paint)
    settings = presets.Preset("U1", "P", "Textured PEI Plate", ("PLA",), ("#000000",))
    project = presets.Project(settings, (model,), (placement,))
    presets.save_project(tmp_path / "p.fleetslice", project)
    assert presets.load_project(tmp_path / "p.fleetslice").objects[0].paint == item.paint

    data = json.loads((tmp_path / "p.fleetslice").read_text())
    data["objects"][0]["paint"] = {"0": "nonsense"}
    (tmp_path / "p.fleetslice").write_text(json.dumps(data))
    with pytest.raises(presets.PresetError):
        presets.load_project(tmp_path / "p.fleetslice")


def test_prusa_painting_is_read_and_damaged_codes_skipped(tmp_path):
    scene.export_3mf(scene.Plate(objects=[scene.PlateObject("a", box(1, 1, 1))]),
                     tmp_path / "a.3mf")
    with zipfile.ZipFile(tmp_path / "a.3mf") as archive:
        text = archive.read("3D/3dmodel.model").decode()
    text = text.replace("<model ", '<model xmlns:s="http://schemas.slic3r.org/3mf/2017/06" ')
    text = text.replace("<triangle ", '<triangle s:mmu_segmentation="8" ', 1)
    text = text.replace('<triangle v1', '<triangle paint_color="zz" v1', 1)
    with zipfile.ZipFile(tmp_path / "b.3mf", "w") as archive:
        archive.writestr("3D/3dmodel.model", text)
    assert mesh.load(tmp_path / "b.3mf")[0].paint == {0: "8"}


def test_support_overrides():
    assert engine.Support(enabled=False).overrides() == {"enable_support": "0"}
    types = ("PLA", "PETG", "PLA", "PLA")
    other = engine.Support(interface_toolhead=2).overrides(types)
    assert (other["support_filament"], other["support_top_z_distance"]) == ("1", "0")
    same = engine.Support(interface_toolhead=3).overrides(types)
    assert (same["support_filament"], same["support_top_z_distance"]) == ("0", "0.2")
    assert all(engine.valid_support_setting(k, v) for k, v in other.items())
    with pytest.raises(ValueError):
        engine.Support(threshold_angle=0).overrides()
    for key, value in (("support_filament", "5"), ("support_top_z_distance", "nan"),
                       ("machine_start_gcode", "M104"), ("enable_support", 1)):
        assert not engine.valid_support_setting(key, value)


def test_presets_drop_invalid_support_settings():
    preset = presets._preset({
        "printer": "U1", "process": "P", "plate": "x", "filaments": ["a"], "colours": ["b"],
        "overrides": {"support_filament": "9", "support_type": "tree(auto)"},
    })
    assert preset.overrides == {"support_type": "tree(auto)"}


def test_engine_prints_painting_and_support_on_the_chosen_toolheads(tmp_path):
    try:
        executable = engine.find_executable()
        profiles = engine.Profiles(engine.find_profiles(executable))
    except engine.EngineError:
        pytest.skip("Snapmaker Orca is not installed")
    types = ("PLA", "PETG", "PLA", "PLA")
    plate = scene.Plate()
    table = np.concatenate([box(10, 10, 6, 15, 15), box(40, 40, 2, 0, 0, 6)])
    item = plate.add(table, "t")
    paint.paint_height(item, 6, 8, 3)
    job = engine.Job(
        model=plate,
        machine="Snapmaker U1 (0.4 nozzle)",
        process="0.20mm Standard @Snapmaker U1 (0.4 nozzle)",
        filaments=tuple(f"Generic {kind} @U1 0.4 nozzle" for kind in types),
        colours=("#FF0000", "#00FF00", "#0000FF", "#FFFF00"),
        overrides=engine.Support(interface_toolhead=2).overrides(types),
    )
    arguments = engine.slice_arguments(profiles, job, tmp_path)
    subprocess.run([str(executable), *arguments], cwd=tmp_path, capture_output=True, timeout=300)
    (made,) = tmp_path.glob("*.gcode")
    paths = gcode.parse(made.read_text())
    used = {(kind, int(tool) + 1) for kind, tool in zip(paths.kinds, paths.tools, strict=True)}
    assert {tool for kind, tool in used if kind == "Support"} == {1}
    assert {tool for kind, tool in used if kind == "Support interface"} == {2}
    assert ("Outer wall", 3) in used


def test_deep_two_sided_splits_are_refused_rather_than_stored_unreadable():
    def nested(levels):
        code = "4"
        for _ in range(levels):
            code = code + "0" + "0" + "2"  # a two-sided split, its first child nested
        return code

    for levels in range(1, 25):
        try:
            stored = paint.normalise(nested(levels))
        except ValueError:
            continue
        assert paint.normalise(stored) == stored
