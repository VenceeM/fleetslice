"""The settings schema is the only way to the engine; these keep it that way."""

import json
import os
import zipfile

import numpy as np
import pytest

from fleetslice import engine, presets, scene, schema

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from fleetslice.gui.document import Document  # noqa: E402
from fleetslice.gui.sidebar import Sidebar  # noqa: E402

OBJ = "v 0 0 0\nv 10 0 0\nv 0 10 0\nv 0 0 10\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"
PLATE = "Textured PEI Plate"
HOSTILE = {
    "machine_start_gcode": "M104 S999", "layer_change_gcode": "M104 S999",
    "filament_start_gcode": "M104 S999", "post_process": "evil", "printhost_apikey": "x",
}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def profiles(tmp_path):
    def write(kind, name, **fields):
        folder = tmp_path / kind
        folder.mkdir(exist_ok=True)
        data = {"name": name, "instantiation": "true", "compatible_printers": ["U1"], **fields}
        (folder / f"{name}.json").write_text(json.dumps(data))

    write("machine", "U1", printable_area=["0x0", "270x270"], printable_height="270",
          nozzle_diameter=["0.4"], min_layer_height=["0.08"], max_layer_height=["0.32"],
          machine_max_speed_x=["500"], default_bed_type=PLATE)
    write("process", "standard", wall_loops="2", outer_wall_speed=["200", "500"],
          support_top_z_distance="0.2", support_filament="0")
    for name, material in (("PLA", "PLA"), ("PETG", "PETG")):
        write("filament", name, filament_type=[material], nozzle_temperature=["220"],
              nozzle_temperature_range_low=["190"], nozzle_temperature_range_high=["240"],
              textured_plate_temp=["65"], textured_plate_temp_initial_layer=["65"],
              cool_plate_temp=["0"], cool_plate_temp_initial_layer=["0"])
    return engine.Profiles(tmp_path)


def job(model, **extra):
    return engine.Job(model, "U1", "standard", ("PLA",) * 4, ("#000000",) * 4, **extra)


def cube_plate(**settings):
    plate = scene.Plate()
    plate.add(np.array([[[0, 0, 0], [10, 0, 0], [0, 10, 5]]], np.float32), "part")
    plate.objects[0].settings = settings
    return plate


def test_the_schema_holds_no_gcode_and_its_defaults_are_accepted():
    for key, setting in {**schema.BY_KEY, **schema.FILAMENT_BY_KEY}.items():
        assert "gcode" not in key and "post" not in key.split("_")
        assert setting.tip
        assert setting.valid(setting.default), key
    assert not any(schema.process_values(HOSTILE) | schema.filament_values(HOSTILE))


@pytest.mark.parametrize("key,value", [
    ("layer_height", "nan"), ("layer_height", "5"), ("wall_loops", "2.5"),
    ("outer_wall_speed", "9000"), ("default_acceleration", "1e9"), ("wall_loops", "1_0"),
    ("sparse_infill_density", "15"), ("seam_position", "back\nM104 S999"),
    ("layer_height", " 0.2"), ("enable_support", "yes"), ("inner_wall_speed", "50%"),
])
def test_values_out_of_range_are_refused(key, value):
    assert not schema.valid(key, value)


@pytest.mark.parametrize("overrides", [
    HOSTILE, {"layer_height": "0.6"}, {"outer_wall_line_width": "1.5"}, {"wall_loops": "x"},
])
def test_no_job_gets_past_the_limits(profiles, tmp_path, overrides):
    model = tmp_path / "part.obj"
    model.write_text(OBJ)
    with pytest.raises(engine.EngineError):
        engine.slice_arguments(profiles, job(model, overrides=overrides), tmp_path)


def test_object_settings_reach_the_engine_and_are_limited(profiles, tmp_path):
    engine.slice_arguments(profiles, job(cube_plate(wall_loops="5")), tmp_path)
    with zipfile.ZipFile(tmp_path / "plate.3mf") as archive:
        config = archive.read("Metadata/model_settings.config").decode()
    assert '<metadata key="wall_loops" value="5"/>' in config
    for bad in ({"machine_start_gcode": "M104 S999"}, {"travel_speed": "100"},
                {"layer_height": "0.6"}):
        with pytest.raises(engine.EngineError):
            engine.slice_arguments(profiles, job(cube_plate(**bad)), tmp_path)


def test_one_object_with_support_counts_its_toolhead():
    plate = cube_plate(enable_support="1")
    assert scene.used_toolheads(plate.objects, {"support_interface_filament": "3"}) == [1, 3]


def test_filament_overrides_are_applied_per_toolhead(profiles, tmp_path):
    hot = {"nozzle_temperature": "230", "bed_temperature": "70", "pressure_advance": "0.03"}
    model = tmp_path / "part.obj"
    model.write_text(OBJ)
    engine.slice_arguments(profiles, job(model, filament_overrides=({}, hot)), tmp_path)
    first, second = (json.loads((tmp_path / f"filament{n}.json").read_text()) for n in (1, 2))
    assert first["nozzle_temperature"] == ["220"]
    assert second["nozzle_temperature"] == ["230"]
    assert second["textured_plate_temp"] == ["70"]
    assert second["enable_pressure_advance"] == ["1"]


@pytest.mark.parametrize("values", [
    {"nozzle_temperature": "260"},  # above this filament's range
    {"bed_temperature": "0"}, {"filament_flow_ratio": "2"}, {"filament_start_gcode": "M104"},
    {"fan_max_speed": "10", "fan_min_speed": "50"},
])
def test_unsafe_filament_overrides_stop_the_slice(profiles, tmp_path, values):
    model = tmp_path / "part.obj"
    model.write_text(OBJ)
    with pytest.raises(engine.EngineError):
        engine.slice_arguments(profiles, job(model, filament_overrides=(values,)), tmp_path)


def test_an_override_cannot_switch_on_a_bed_the_filament_forbids(profiles, tmp_path):
    model = tmp_path / "part.obj"
    model.write_text(OBJ)
    warm = ({"bed_temperature": "60"},)
    with pytest.raises(engine.EngineError, match="Cool Plate"):
        engine.slice_arguments(
            profiles, job(model, plate="Cool Plate", filament_overrides=warm), tmp_path
        )
    merged = schema.with_filament_overrides(
        profiles.resolve("filament", "PLA"), warm[0], "cool_plate_temp"
    )
    assert merged["cool_plate_temp"] == ["0"]


def test_presets_and_projects_keep_only_what_is_safe(tmp_path):
    fields = {
        "printer": "U1", "process": "standard", "plate": PLATE, "filaments": ["PLA"],
        "colours": ["#000000"], "overrides": HOSTILE | {"wall_loops": "4", "layer_height": "9"},
        "filament_overrides": [HOSTILE | {"nozzle_temperature": "900", "fan_max_speed": "50"}],
    }
    placement = {
        "model": 0, "part": 0, "name": "n", "x": 0, "y": 0, "rotation": [0, 0, 0],
        "scale": [1, 1, 1], "mirrored": [0, 0, 0], "toolhead": 1,
        "settings": HOSTILE | {"wall_loops": "6", "travel_speed": "100"},
    }
    path = tmp_path / "x.fleetslice"
    path.write_text(json.dumps({"settings": fields, "models": ["a.obj"], "objects": [placement]}))
    project = presets.load_project(path)
    assert project.settings.overrides == {"wall_loops": "4"}
    assert project.settings.filament_overrides == ({"fan_max_speed": "50"},)
    assert project.objects[0].settings == {"wall_loops": "6"}


def test_object_settings_and_filament_overrides_survive_a_project(tmp_path):
    model = tmp_path / "part.obj"
    model.write_text(OBJ)
    document = Document()
    (item,) = document.add_file(model)
    document.set_settings(item, {"wall_loops": "5"})
    settings = presets.Preset(
        "p", "q", "r", ("f",), ("#000000",), filament_overrides=({"fan_max_speed": "50"},)
    )
    presets.save_project(tmp_path / "x.fleetslice", document.project(settings))
    project = presets.load_project(tmp_path / "x.fleetslice")
    other = Document()
    assert other.open_project(project) == []
    assert other.plate.objects[0].settings == {"wall_loops": "5"}
    assert project.settings == settings
    document.undo()
    assert document.plate.objects[0].settings == {}


def test_the_editor_tracks_changes_and_resets(app, profiles):
    sidebar = Sidebar()
    sidebar.set_profiles(profiles)
    changes = []
    sidebar.changed.connect(lambda: changes.append(1))
    sidebar.fields["outer_wall_speed"].setValue(120)
    assert sidebar.overrides() == {"outer_wall_speed": "120"}
    sidebar.fields["outer_wall_speed"].setValue(200)  # the preset's own
    assert sidebar.overrides() == {} and len(changes) == 2
    sidebar.fields["wall_loops"].setValue(6)
    sidebar.panel.reset("wall_loops")
    assert sidebar.overrides() == {}
    sidebar.panel.search.setText("infill pattern")
    assert not sidebar.panel.rows["sparse_infill_pattern"].isHidden()
    assert sidebar.panel.rows["wall_loops"].isHidden()


def test_changing_filament_drops_its_temperatures(app, profiles):
    sidebar = Sidebar()
    sidebar.set_profiles(profiles)
    for box in sidebar.filaments:
        box.setCurrentText("PLA")
    assert sidebar.set_filament(0, {"nozzle_temperature": "235"}) == []
    assert sidebar.set_filament(1, {"nozzle_temperature": "290"}) == ["nozzle_temperature"]
    saved = sidebar.current()
    assert saved.filament_overrides[0] == {"nozzle_temperature": "235"}
    assert sidebar.resolved_filament(1)["nozzle_temperature"] == ["235"]
    sidebar.filaments[0].setCurrentText("PETG")
    assert sidebar.current().filament_overrides == ()
    assert sidebar.restore(saved) == []
    assert sidebar.current().filament_overrides == saved.filament_overrides


def test_a_typed_support_gap_beats_the_one_the_materials_suggest(app, profiles):
    sidebar = Sidebar()
    sidebar.set_profiles(profiles)
    for box, name in zip(sidebar.filaments, ("PLA", "PETG", "PLA", "PLA"), strict=True):
        box.setCurrentText(name)
    assert sidebar.apply({"enable_support": "1", "support_interface_filament": "2"}) == []
    assert sidebar.slicing_overrides()["support_top_z_distance"] == "0"
    assert sidebar.apply({"support_top_z_distance": "0.2"}) == []
    assert sidebar.slicing_overrides()["support_top_z_distance"] == "0.2"
