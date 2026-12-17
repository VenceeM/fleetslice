"""Bambu Lab slicing: what differs from the U1, without an engine, and with one if installed."""

import json
import zipfile

import numpy as np
import pytest

from fleetslice import engine, gcode, package, scene

P1S = "Bambu Lab P1S 0.4 nozzle"
MACHINE = {
    "printer_model": "Bambu Lab P1S",
    "printable_area": ["0x0", "256x0", "256x256", "0x256"],
    "bed_exclude_area": ["0x0", "18x0", "18x28", "0x28"],
    "printable_height": "250",
    "nozzle_diameter": ["0.4"],
}


@pytest.fixture
def profiles(tmp_path):
    def write(vendor, kind, name, **fields):
        folder = tmp_path / vendor / kind
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({"name": name, **fields}))

    write("BBL", "machine", P1S, instantiation="true", **MACHINE)
    write("BBL", "machine", "Bambu Lab X1 0.4 nozzle", instantiation="true",
          **MACHINE | {"printer_model": "Bambu Lab X1"})
    write("BBL", "machine", "Bambu Lab P1S", default_bed_type="Textured PEI Plate",
          not_support_bed_type="Smooth Cool Plate;Engineering Plate")
    write("BBL", "process", "standard", instantiation="true", compatible_printers=[P1S])
    write("OrcaFilamentLibrary", "filament", "base", filament_type=["PLA"])
    write("OrcaFilamentLibrary", "filament", "shared", instantiation="true")
    write("BBL", "filament", "PLA", inherits="base", instantiation="true",
          compatible_printers=[P1S], textured_plate_temp=["55"])
    return engine.Profiles(tmp_path / "BBL", engine.BAMBU_MODELS)


def test_only_the_offered_printers_and_the_shared_library_is_only_inherited(profiles):
    assert profiles.names("machine") == [P1S]
    assert profiles.names("filament") == ["PLA"]
    assert profiles.resolve("filament", "PLA")["filament_type"] == ["PLA"]


def test_default_and_refused_plates_come_from_the_printer_model(profiles):
    machine = profiles.resolve("machine", P1S)
    assert engine.default_plate(profiles, machine) == "Textured PEI Plate"
    plates = engine.plates_for(profiles, machine)
    assert "Cool Plate" not in plates and "Engineering Plate" not in plates


def triangle(x, y):
    return np.array([[[x, y, 0], [x + 10, y, 0], [x, y + 10, 5]]], np.float32)


def test_the_excluded_corner_is_kept_clear():
    plate = scene.Plate(scene.Bed.from_machine(MACHINE))
    item = scene.PlateObject("t", triangle(0, 0), 8, 8)
    plate.objects.append(item)
    assert any("keeps clear" in problem for problem in plate.problems())
    assert not plate.arrange() and not plate.problems()


def test_colours_are_dropped_for_a_single_filament_printer(profiles, tmp_path):
    plate = scene.Plate(scene.Bed.from_machine(MACHINE))
    plate.add(triangle(0, 0), "a", toolhead=3)
    plate.add(triangle(0, 0), "b", toolhead=2)
    assert plate.used_toolheads({}) == [1]
    job = engine.Job(plate, P1S, "standard", ("PLA",), ("#ffffff",),
                     overrides={"support_filament": "2"})
    arguments = engine.slice_arguments(profiles, job, tmp_path)
    assert arguments[arguments.index("--export-3mf") + 1] == engine.PACKAGE
    process = json.loads((tmp_path / "process.json").read_text())
    assert process["support_filament"] == "0"
    assert process["curr_bed_type"] == "Textured PEI Plate"
    with zipfile.ZipFile(tmp_path / "plate.3mf") as archive:
        settings = archive.read("Metadata/model_settings.config").decode()
    assert settings.count('key="extruder" value="1"') == 2
    assert [item.toolhead for item in plate.objects] == [3, 2]  # the user's plate is kept


def test_bambu_gcode_is_read():
    paths = gcode.parse(
        "; model printing time: 1m 0s; total estimated time: 2m 30s\n"
        "T1000\n"
        "; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; LAYER_HEIGHT: 0.2\n"
        "; FEATURE: Outer wall\n"
        "G1 X10 Y10 F300;no space before this comment\n"
        "G1 X20 Y10 E1\n"
        "T65535\n"
    )
    assert paths.kinds == ["Outer wall"] and paths.time_seconds == 150
    assert list(paths.tools) == [0] and paths.tool_changes == 0
    assert paths.layer_z[0] == pytest.approx(0.2)


def test_real_engine_slices_every_offered_printer(tmp_path):
    executable = engine.find_bambu_executable()
    if executable is None:
        pytest.skip("OrcaSlicer is not installed")
    from fleetslice import automation, calibration

    calibration.write_tower(tmp_path / "model.stl", 1)
    for model in engine.BAMBU_MODELS:
        settings = automation.SliceSettings(machine=f"{model} 0.4 nozzle")
        [result] = automation.slice_models([tmp_path / "model.stl"], tmp_path / model, settings)
        if result.error and "libOpenGL" in result.error:
            pytest.skip("OrcaSlicer cannot start here")
        assert result.error is None
        [output] = result.outputs
        assert output.name == "model.gcode.3mf"
        assert package.printer_model(output) == model
