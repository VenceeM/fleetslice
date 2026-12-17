import json
import subprocess

import numpy as np
import pytest

from fleetslice import engine, mesh, scene

TRIANGLE = [[0, 0, 0], [10, 0, 0], [0, 10, 5]]


def test_ascii_and_binary_stl_agree(tmp_path):
    ascii_file = tmp_path / "a.stl"
    ascii_file.write_text(
        "solid t\nfacet normal 0 0 1\nouter loop\n"
        + "".join(f"vertex {x} {y} {z}\n" for x, y, z in TRIANGLE)
        + "endloop\nendfacet\nendsolid t\n"
    )
    binary_file = tmp_path / "b.stl"
    face = np.zeros(1, mesh._BINARY_FACE)
    face["corners"] = TRIANGLE
    header = b"solid but binary".ljust(80, b" ")
    binary_file.write_bytes(header + (1).to_bytes(4, "little") + face.tobytes())
    assert np.array_equal(mesh.load_stl(ascii_file), mesh.load_stl(binary_file))


def test_garbage_is_rejected(tmp_path):
    path = tmp_path / "bad.stl"
    path.write_bytes(b"not a model")
    with pytest.raises(mesh.MeshError):
        mesh.load_stl(path)


def test_model_is_centred_and_rests_on_bed():
    placed = mesh.centred_on_bed(np.array([TRIANGLE], np.float32) - 50, (270, 270))
    low, high = placed.min(axis=(0, 1)), placed.max(axis=(0, 1))
    assert list((low + high)[:2] / 2) == [135, 135]
    assert low[2] == 0


@pytest.fixture
def profiles(tmp_path):
    def write(kind, name, **fields):
        folder = tmp_path / kind
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({"name": name, **fields}))

    write("machine", "U1", instantiation="true", default_bed_type="Textured PEI Plate")
    write("process", "base", layer_height="0.2", walls="2")
    write("process", "fine", inherits="base", instantiation="true",
          layer_height="0.1", compatible_printers=["U1"])
    write("process", "other", instantiation="true", compatible_printers=["X"])
    write("filament", "PLA", instantiation="true", compatible_printers=["U1"])
    return engine.Profiles(tmp_path)


def test_inheritance_and_compatibility(profiles):
    assert profiles.names("process", "U1") == ["fine"]
    resolved = profiles.resolve("process", "fine")
    assert (resolved["layer_height"], resolved["walls"]) == ("0.1", "2")
    assert "inherits" not in resolved


def test_slice_arguments_write_whole_profiles(profiles, tmp_path):
    job = engine.Job(
        model=tmp_path / "m.stl", machine="U1", process="fine",
        filaments=("PLA", "PLA"), colours=("#FF0000", "#00FF00"),
        toolhead=2, overrides={"wall_loops": "5"},
    )
    arguments = engine.slice_arguments(profiles, job, tmp_path)
    assert arguments[-1] == str(job.model)
    assert arguments[arguments.index("--load-filament-ids") + 1] == "2"
    process = json.loads((tmp_path / "process.json").read_text())
    assert (process["wall_loops"], process["curr_bed_type"]) == ("5", "Textured PEI Plate")
    second = json.loads((tmp_path / "filament2.json").read_text())
    assert second["filament_colour"] == ["#00FF00"]


@pytest.mark.parametrize(
    ("second", "expected"), [("PETG", ("2", "2")), ("PLA", (None, None))]
)
def test_support_is_not_left_to_a_mix_of_materials(profiles, tmp_path, second, expected):
    for name, material in (("A", "PLA"), ("B", second)):
        (tmp_path / "filament" / f"{name}.json").write_text(
            json.dumps({"name": name, "filament_type": [material]})
        )
    profiles = engine.Profiles(tmp_path)
    job = engine.Job(
        model=tmp_path / "m.stl", machine="U1", process="fine", filaments=("A", "B"),
        colours=("#FF0000", "#00FF00"), toolhead=2,
        overrides={"enable_support": "1", "support_interface_filament": "1"}
        if second != "PLA" else {"enable_support": "1"},
    )
    engine.slice_arguments(profiles, job, tmp_path)
    process = json.loads((tmp_path / "process.json").read_text())
    body = process.get("support_filament")
    if second == "PLA":
        assert body is None
    else:
        assert (body, process["support_interface_filament"]) == ("2", "1")


def test_chosen_plate_wins(profiles, tmp_path):
    job = engine.Job(
        model=tmp_path / "m.stl", machine="U1", process="fine",
        filaments=("PLA",), colours=("#FF0000",), plate="Cool Plate",
    )
    engine.slice_arguments(profiles, job, tmp_path)
    assert json.loads((tmp_path / "process.json").read_text())["curr_bed_type"] == "Cool Plate"


def test_bed_size():
    machine = {"printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"],
               "printable_height": "270.05"}
    assert engine.bed_of(machine) == (270, 270, 270.05)


def test_missing_engine(tmp_path):
    with pytest.raises(engine.EngineError):
        engine.find_executable(str(tmp_path / "nope"))


def test_profile_with_byte_order_mark(tmp_path):
    (tmp_path / "machine").mkdir()
    (tmp_path / "machine" / "a.json").write_text(
        '{"name": "U1", "instantiation": "true"}', encoding="utf-8-sig"
    )
    assert engine.Profiles(tmp_path).names("machine") == ["U1"]


def test_the_real_engine_honours_object_and_filament_settings(tmp_path):
    try:
        executable = engine.find_executable()
        real = engine.Profiles(engine.find_profiles(executable))
    except engine.EngineError:
        pytest.skip("Snapmaker Orca is not installed")
    machine = "Snapmaker U1 (0.4 nozzle)"
    process = engine.preferred(real.names("process", machine), "0.20mm Standard")
    filament = engine.preferred(real.names("filament", machine), "Generic PLA @U1")
    plate = scene.Plate(scene.Bed.from_machine(real.resolve("machine", machine)))
    corners = np.array(
        [[x, y, z] for z in (0, 6) for y in (0, 20) for x in (0, 20)], np.float32
    )
    faces = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4),
             (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    plate.add(corners[np.array(faces)], "plain")
    plate.add(corners[np.array(faces)], "thick").settings = {"wall_loops": "4"}
    job = engine.Job(
        plate, machine, process, (filament,) * 4, ("#000000",) * 4,
        overrides={"seam_position": "back"},
        filament_overrides=({"nozzle_temperature": "231"},),
    )
    subprocess.run(
        [str(executable), *engine.slice_arguments(real, job, tmp_path)],
        cwd=tmp_path, check=True, capture_output=True, timeout=300,
    )
    text = next(tmp_path.glob("*.gcode")).read_text(encoding="utf-8", errors="replace")
    assert "M104 S231" in text or "M104 T0 S231" in text
    walls = {"plain": 0, "thick": 0}
    current = None
    for line in text.splitlines():
        if line.startswith("EXCLUDE_OBJECT_START"):
            current = line.split("NAME=")[1].split("_")[0]
        elif line.startswith(";TYPE:Inner wall") and current:
            walls[current] += 1
        elif line.startswith("G1 ") and " E" in line and current:
            walls[current] += 1
    assert walls["thick"] > walls["plain"]
