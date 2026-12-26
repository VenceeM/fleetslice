"""Regressions for faults that could spoil a print or lose work."""

import json
import os
import zipfile
from types import SimpleNamespace

import pytest

from fleetslice import calibration, engine, mesh, presets, scene

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from fleetslice.gui.document import Document  # noqa: E402
from fleetslice.gui.files import Files  # noqa: E402
from fleetslice.gui.sidebar import Sidebar  # noqa: E402
from fleetslice.gui.window import Window  # noqa: E402

MODEL = "v 0 0 0\nv 10 0 0\nv 0 10 0\nv 0 0 10\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"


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

    write("machine", "U1", printable_area=["0x0", "270x270"], printable_height="270")
    write("process", "standard", wall_loops="2")
    write("filament", "PLA", eng_plate_temp_initial_layer=["0"], eng_plate_temp=["0"],
          textured_plate_temp=["65"])
    return engine.Profiles(tmp_path)


def test_a_material_is_not_sliced_with_the_bed_off(profiles, tmp_path):
    model = tmp_path / "part.obj"
    model.write_text(MODEL)
    plate = scene.Plate()
    plate.load(model)
    for what in (model, plate):
        job = engine.Job(what, "U1", "standard", ("PLA",), ("#000000",), plate="Engineering Plate")
        with pytest.raises(engine.EngineError, match="Engineering Plate"):
            engine.slice_arguments(profiles, job, tmp_path)


def test_presets_cannot_set_arbitrary_engine_settings(app, profiles):
    sidebar = Sidebar()
    sidebar.set_profiles(profiles)
    hostile = {"layer_change_gcode": "M104 S999", "post_process": "evil", "brim_width": "5"}
    preset = presets.Preset("U1", "standard", "Textured PEI Plate", ("PLA",), ("#000000",),
                            overrides=hostile | {"wall_loops": "4"})
    missing = sidebar.restore(preset)
    assert sidebar.overrides() == {"brim_width": "5", "wall_loops": "4"}
    assert {"layer_change_gcode", "post_process"} <= set(missing)


@pytest.mark.parametrize("bad", ["abc", "inf", "nan"])
def test_a_bad_value_does_not_stop_later_edits_being_noticed(app, profiles, bad):
    sidebar = Sidebar()
    sidebar.set_profiles(profiles)
    assert sidebar.apply({"wall_loops": bad}) == ["wall_loops"]
    changes = []
    sidebar.changed.connect(lambda: changes.append(1))
    sidebar.fields["wall_loops"].setValue(7)
    assert changes


def test_a_change_while_slicing_cancels_the_slice():
    done = []
    window = SimpleNamespace(
        slicer=SimpleNamespace(busy=True, cancel=lambda: done.append("cancel")),
        say=done.append, slices={}, drop_slices=lambda: None,
    )
    window.stop_slicing = lambda why: window.slicer.cancel()
    Window.invalidate(window, "changed")
    assert done == ["cancel", "changed"]


class Plate(Files):
    def __init__(self):
        self.document = Document()
        self.project_path = None
        self.sidebar = SimpleNamespace(ready=lambda: False)
        self.mark_saved()

    def say(self, text):
        pass


def test_unsaved_plate_is_asked_about_before_closing(tmp_path, monkeypatch):
    model = tmp_path / "part.obj"
    model.write_text(MODEL)
    window = Plate()
    assert window.confirm_close()
    window.document.add_file(model)
    answers = QMessageBox.StandardButton
    for answer, closes in ((answers.Cancel, False), (answers.Discard, True)):
        monkeypatch.setattr(QMessageBox, "question", lambda *_, a=answer: a)
        assert window.confirm_close() is closes
    window.mark_saved()
    assert not window.unsaved()
    window.document.move(20, 20)
    window.document.select(window.document.plate.objects[0])
    window.document.move(20, 20)
    assert window.unsaved()


@pytest.mark.parametrize(
    "name,text",
    [("huge.obj", "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 99999999999999999999\n"),
     ("far.obj", "v 0 0 0\nv 3e38 0 0\nv 0 1 0\nf 1 2 3\n")],
)
def test_damaged_models_are_refused(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    with pytest.raises(mesh.MeshError):
        mesh.load(path)


def test_encrypted_and_oversized_archives_are_refused(tmp_path, monkeypatch):
    path = tmp_path / "a.3mf"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("3D/3dmodel.model", "<model/>" + " " * 10_000)
    data = bytearray(path.read_bytes())
    data[6] |= 1  # the "encrypted" flag, in the local and central headers
    data[data.find(b"PK\x01\x02") + 8] |= 1
    encrypted = tmp_path / "b.3mf"
    encrypted.write_bytes(data)
    with pytest.raises(mesh.MeshError):
        mesh.load(encrypted)
    monkeypatch.setattr(mesh, "MAX_BYTES", 5000)
    with pytest.raises(mesh.MeshError, match="too large"):
        mesh.load(path)


@pytest.mark.parametrize("field,value", [("model", float("inf")), ("toolhead", 99), ("x", 1e30)])
def test_damaged_project_layout_is_refused(tmp_path, field, value):
    placement = {"model": 0, "part": 0, "name": "n", "x": 0, "y": 0, "rotation": [0, 0, 0],
                 "scale": [1, 1, 1], "mirrored": [0, 0, 0], "toolhead": 1, field: value}
    settings = {"printer": "a", "process": "b", "plate": "c", "filaments": ["f"],
                "colours": ["#000000"]}
    path = tmp_path / "x.fleetslice"
    path.write_text(json.dumps(
        {"settings": settings, "models": ["a.stl"], "objects": [placement]}
    ))
    with pytest.raises(presets.PresetError):
        presets.load_project(path)


def test_tower_stays_within_the_hot_end_rating():
    with pytest.raises(calibration.CalibrationError):
        calibration.set_temperatures("", [320])
