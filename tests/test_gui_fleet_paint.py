"""Painting, support choices and the waiting reasons as the window uses them."""

import os

import numpy as np
import pytest

from fleetslice import config, engine, fleet, paint, presets, print_queue
from fleetslice.connectors import Filament, Status
from fleetslice.gui import waiting
from fleetslice.gui.document import Document

QtWidgets = pytest.importorskip("PySide6.QtWidgets")


def box(size=10.0):
    v = np.array(
        [[i * size, j * size, k * size] for k in (0, 1) for j in (0, 1) for i in (0, 1)],
        np.float32,
    )
    faces = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4),
             (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return v[np.array(faces)]


@pytest.fixture(scope="module")
def application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_a_stroke_is_one_undo_step():
    document = Document()
    with document.editing() as plate:
        item = plate.add(box(), "a")
    document.begin()
    paint.paint_faces(item, [0], 2)
    paint.paint_faces(item, [1], 3)
    document.commit()
    assert document.plate.objects[0].paint == {0: "8", 1: "0C"}
    document.undo()
    assert document.plate.objects[0].paint == {}
    document.redo()
    assert document.plate.objects[0].paint == {0: "8", 1: "0C"}


def test_painting_is_saved_in_projects_and_misfits_are_reported(tmp_path):
    model = tmp_path / "part.obj"
    model.write_text(
        "v 0 0 0\nv 10 0 0\nv 0 10 0\nv 0 0 10\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"
    )
    document = Document()
    (item,) = document.add_file(model)
    paint.paint_faces(item, [1, 3], 4)
    settings = presets.Preset("p", "q", "r", ("f",), ("#000000",))
    presets.save_project(tmp_path / "x.fleetslice", document.project(settings))
    other = Document()
    assert other.open_project(presets.load_project(tmp_path / "x.fleetslice")) == []
    assert other.plate.objects[0].paint == item.paint
    model.write_text("v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 3\n")
    problems = other.open_project(presets.load_project(tmp_path / "x.fleetslice"))
    assert "painting" in problems[0] and other.plate.objects[0].paint == {}


class Profiles:
    """Just enough of engine.Profiles for the sidebar."""

    def names(self, kind, printer=None):
        return {"machine": ["U1"], "process": ["standard"], "filament": ["PLA", "PETG"]}[kind]

    def resolve(self, kind, name):
        if kind == "filament":
            return {"filament_type": [name]}
        return {"support_filament": "0"} if kind == "process" else {}


def test_support_choices(application, tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    from fleetslice.gui.sidebar import Sidebar

    sidebar = Sidebar()
    sidebar.set_profiles(Profiles())
    sidebar.filaments[1].setCurrentText("PETG")
    assert sidebar.apply({"enable_support": "1", "support_interface_filament": "2"}) == []
    assert sidebar.slicing_overrides()["support_top_z_distance"] == "0"  # PETG under PLA
    # What follows from the materials is not saved, so it cannot go stale.
    assert "support_top_z_distance" not in sidebar.current().overrides
    sidebar.filaments[1].setCurrentText("PLA")
    assert sidebar.slicing_overrides()["support_top_z_distance"] == "0.2"

    bad = {"support_filament": "7", "support_top_z_distance": "nan", "layer_gcode": "M104"}
    assert sidebar.apply(bad) == list(bad)
    assert sidebar.apply({"support_bottom_z_distance": "0.1"}) == []
    assert sidebar.restore(sidebar.current()) == []
    assert sidebar.overrides()["support_bottom_z_distance"] == "0.1"
    assert all(
        engine.valid_support_setting(k, v) for k, v in sidebar.slicing_overrides().items()
    )


def test_waiting_reasons():
    job = print_queue.Job("j", "a.gcode", 2, 0, "Snapmaker U1", (0.4,),
                          (print_queue.Tool(0, "PLA"),))
    state = print_queue.State({"j": job})
    printer = config.Printer("moonraker", "http://u1", model="Snapmaker U1", nozzles=(0.4,))

    def seen(material, status="standby"):
        return {"u1": fleet.Snapshot(
            "u1", printer, Status(status, None, 0.0, ()), filaments=(Filament(material),)
        )}

    assert "not been checked" in waiting.reason(job, state, {}, False)
    assert "needs PLA" in waiting.reason(job, state, seen("ABS"), True)
    assert "once the dispatcher" in waiting.reason(job, state, seen("PLA"), False)
    assert "free printer" in waiting.reason(job, state, seen("PLA", "printing"), True)
    state.runs.append(print_queue.Run("r", "j", "a.gcode", "u1", "http://u1", "a", "staged"))
    text = waiting.reason(job, state, seen("PLA"), True)
    assert "auto-start is off" in text and "not marked clear" in text
    job.held = "check it"
    assert "Held: check it" in waiting.reason(job, state, seen("PLA"), True)


def test_the_device_tab_contacts_nothing_by_itself(application, tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    from fleetslice.gui.device import DevicePage

    config.save({"u1": config.Printer("moonraker", "http://127.0.0.1:9", model="Snapmaker U1")})
    page = DevicePage()
    assert list(page.cards) == ["u1"]
    assert not page.monitor.monitoring and not page.monitor.dispatching
    assert not page.cards["u1"].auto.isChecked()
    page.shutdown()


def test_saving_a_printer_does_not_undo_auto_start_turned_off_meanwhile(
    application, tmp_path, monkeypatch
):
    from fleetslice.gui.printer_dialog import PrinterDialog

    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    config.save({"u1": config.Printer("moonraker", "http://127.0.0.1:1", auto_start=True)})
    dialog = PrinterDialog(None, "u1")
    config.update("u1", auto_start=False)  # from the command line, while the dialog is open
    dialog.save()
    assert config.load()["u1"].auto_start is False
