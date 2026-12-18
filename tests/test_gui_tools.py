"""Repair, auto-orient, thumbnails, spools and statistics in the window."""

import os
import tempfile
import time
import zipfile

import numpy as np
import pytest

from fleetslice import engine, fleet, inventory, package, print_queue, scene, thumbnails
from fleetslice.connectors import Filament
from fleetslice.gui import waiting

QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(application, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from fleetslice.gui import window as window_module

    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        window_module, "QSettings", lambda *_: QSettings(ini, QSettings.Format.IniFormat)
    )

    def none_found(chosen=None):
        raise engine.EngineError("Snapmaker Orca was not found")

    monkeypatch.setattr(engine, "load_engines", none_found)
    made = window_module.Window()
    made.reports = []
    made.show_report = lambda title, text: made.reports.append(text)
    yield made
    made.mark_saved()
    made.close()


def pump(application, ready):
    end = time.monotonic() + 10
    while not ready():
        assert time.monotonic() < end, "timed out"
        application.processEvents()
        time.sleep(0.01)


def box(x=20.0, y=20.0, z=20.0):
    corners = np.array([[i, j, k] for i in (0, x) for j in (0, y) for k in (0, z)], np.float32)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return corners[np.array(faces)]


def add(window, triangles, name="part"):
    with window.document.editing() as plate:
        item = plate.add(triangles, name)
    window.document.select(item)
    return item


@pytest.mark.parametrize("big", [False, True])
def test_repair_closes_holes_and_can_be_undone(window, application, monkeypatch, big):
    from fleetslice.gui import model_tools

    if big:
        monkeypatch.setattr(model_tools, "BIG", 1)  # through the worker thread
    add(window, box()[:-1])
    assert window.repair_action.isEnabled()
    window.repair_open_meshes()
    pump(application, lambda: not window.working)
    assert len(window.document.plate.objects[0].triangles) == 12
    assert "1 hole closed with 1 new face." in window.reports[-1]
    window.document.undo()
    assert len(window.document.plate.objects[0].triangles) == 11


def test_repair_leaves_a_model_edited_meanwhile(window, application, monkeypatch):
    from fleetslice.gui import model_tools

    monkeypatch.setattr(model_tools, "BIG", 1)
    item = add(window, box()[:-1])
    window.repair_selected()
    item.paint = {0: "4"}
    pump(application, lambda: not window.working)
    assert len(item.triangles) == 11 and "left alone" in window.reports[-1]


@pytest.mark.parametrize("big", [False, True])
def test_auto_prepare_repairs_turns_and_arranges_everything_in_one_undo(
    window, application, monkeypatch, big
):
    from fleetslice.gui import model_tools

    if big:
        monkeypatch.setattr(model_tools, "BIG", 1)
    flat = add(window, box(2, 30, 40))
    holed = add(window, box()[:-1])
    holed.x, holed.y = flat.x, flat.y  # on top of each other
    window.auto_prepare()
    pump(application, lambda: not window.working)
    assert flat.size[2] == pytest.approx(2, abs=0.01)
    assert len(holed.triangles) == 12
    assert not window.document.plate.problems()
    assert "repaired 1, turned 1, arranged" in window.message.text()
    window.document.undo()
    back = window.document.plate.objects
    assert back[0].size[2] == pytest.approx(40, abs=0.01) and len(back[1].triangles) == 11


def test_adding_models_prepares_the_plate_only_when_the_switch_is_on(window, tmp_path):
    lines = ["solid s"]
    for a, b, c in box(2, 30, 40):
        lines += ["facet normal 0 0 0", "outer loop"]
        lines += [f"vertex {x} {y} {z}" for x, y, z in (a, b, c)] + ["endloop", "endfacet"]
    path = tmp_path / "plate.stl"
    path.write_text("\n".join([*lines, "endsolid s"]))
    window.open_paths([path])
    assert window.document.plate.objects[0].size[2] == pytest.approx(40, abs=0.01)
    window.new_plate()
    window.set_auto_prepare(True)
    assert window.auto_action.isChecked()
    window.open_paths([path])
    assert window.document.plate.objects[0].size[2] == pytest.approx(2, abs=0.01)


def test_auto_orient_lays_a_plate_down_and_explains(window):
    item = add(window, box(2, 30, 40))
    window.auto_orient_selected()
    assert item.size[2] == pytest.approx(2, abs=0.01)
    assert "rests on the bed" in window.message.text()
    window.document.undo()
    assert window.document.plate.objects[0].size[2] == pytest.approx(40, abs=0.01)


def test_pictures_are_added_and_failure_is_only_a_warning(tmp_path, monkeypatch):
    from fleetslice.gui.slicing import add_pictures

    plate = scene.Plate()
    plate.add(box(), "part")
    path = tmp_path / "a.gcode"
    path.write_text("; thumbnails = 48x48/PNG\nG28\n")
    assert add_pictures(path, plate, ("#FF0000",)) == ""
    assert "; thumbnail begin 48x48" in path.read_text()

    def broken(*_):
        raise package.PackageError("damaged")

    monkeypatch.setattr(thumbnails, "embed_plate", broken)
    assert "damaged" in add_pictures(path, plate, ("#FF0000",))


def queued(grams):
    tools = (print_queue.Tool(0, "PLA", None, grams),)
    return print_queue.Job("j", "part.gcode", 1, 0, "Snapmaker U1", (0.4,), tools)


def test_a_light_spool_is_a_waiting_reason(tmp_path):
    from fleetslice import config

    store = inventory.Inventory(tmp_path)
    spool = store.add("Red", "PLA", 1000, remaining=5)
    store.assign(spool.id, "u1", 0)
    printer = config.Printer("http://127.0.0.1:1", "moonraker", model="Snapmaker U1",
                             nozzles=(0.4,), filaments=(Filament("PLA"),))
    job = queued(50.0)
    state = print_queue.State(jobs={job.id: job})
    status = type("Status", (), {"state": "standby", "filename": None})()
    found = {"u1": fleet.Snapshot("u1", printer, status, filaments=printer.filaments)}
    usage = store.load()
    assert print_queue.incompatibility(job, found["u1"]) is None
    assert "not enough filament" in waiting.reason(job, state, found, True, usage)
    usage.hold_when_low = False
    assert "Low filament" in waiting.reason(job, state, found, True, usage)


def test_spools_and_statistics_show_the_records(window, application):
    device = window.device
    store = print_queue.PrintQueue().inventory
    spool = store.add("Red", "PLA", 1000)
    store.assign(spool.id, "u1", 1)
    device.queue.reload()
    pump(application, lambda: device.spools.list.count() == 1)
    assert "toolhead 2" in device.spools.list.item(0).text()
    record = inventory.Record("r", "part", "u1", "done", time.time(), 3600, (12.0,), ("PLA",),
                              (None,))
    device.statistics.show_records([record])
    assert device.statistics.values["done"].text() == "1"
    assert device.statistics.values["grams"].text() == "12 g"
    window.show_device("Statistics")
    assert device.tabs.tabText(device.tabs.currentIndex()) == "Statistics"


def test_the_spool_dialog_asks_for_a_name(application):
    from fleetslice.gui.spools import SpoolDialog

    dialog = SpoolDialog(["u1"])
    dialog._check()
    assert dialog.result() == 0 and "name" in dialog.message.text()
    dialog.name.setText("Red")
    dialog.weight.setValue(750)
    dialog._check()
    assert dialog.values()["remaining"] == 750 and dialog.loaded() == (None, 0)



def test_narrowing_a_printers_limits_is_not_a_change(application):
    from fleetslice import schema
    from fleetslice.gui.settings_panel import SettingsPanel

    panel = SettingsPanel(schema.PROCESS, schema.TABS)
    panel.load({"travel_speed": "700"})
    panel.set_limits(lambda setting: (setting.low, min(setting.high, 300)))
    assert panel.overrides() == {} and panel.rows["travel_speed"].value() == "700"


def test_editing_a_spool_name_leaves_its_weight_alone(application, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from fleetslice import inventory
    from fleetslice.gui import spools

    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    store = inventory.Inventory()
    spool = store.add("Red", "PLA", 1000, remaining=512.37)
    panel = spools.SpoolPanel(lambda: [])
    panel.show_usage(store.load())
    panel.list.setCurrentRow(0)

    def rename(dialog):
        dialog.name.setText("Crimson")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(spools.SpoolDialog, "exec", rename)
    panel._change = lambda work: work(store)
    panel.edit()
    found = store.load().spools[spool.id]
    assert (found.name, found.remaining) == ("Crimson", 512.37)


def test_found_printer_fills_in_the_add_dialog(application, tmp_path, monkeypatch):
    from fleetslice import discovery
    from fleetslice.gui.printer_dialog import PrinterDialog

    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    mini = discovery.Found("bambu", "192.168.1.50", "Desk mini", "Bambu Lab A1 mini",
                           "0309DA1", "Bambu Lab A1 mini")
    monkeypatch.setattr(discovery, "discover", lambda: [mini])
    dialog = PrinterDialog()
    dialog.find_printers()
    pump(application, lambda: dialog.found_list.count() > 0)
    dialog._use_found(1)
    assert (dialog.kind.currentText(), dialog.address.text()) == ("bambu", "192.168.1.50")
    assert dialog.serial.text() == "0309DA1" and dialog.model.currentText() == mini.model
    assert dialog.name.text() == "desk-mini" and "access code" in dialog.message.text()
    dialog.workers.deleteLater()


def test_filament_advice_names_the_slots_to_use():
    from fleetslice.gui.print_dialog import filament_advice

    loaded = [Filament("PETG"), Filament("PLA"), Filament("PLA"), Filament()]
    text, usable = filament_advice(["PLA"], loaded, bambu=True)
    assert usable and "Use slots 2, 3" in text and "Slot 1: PETG" in text
    text, usable = filament_advice(["ABS"], loaded, bambu=True)
    assert not usable and "none of the printer's filament is ABS" in text
    assert filament_advice(["PLA"], [], bambu=True)[1]  # unknown: the person checks


def test_print_dialog_checks_then_sends_without_starting(window, application, tmp_path):
    from fleetslice import config
    from fleetslice.connectors import Status
    from fleetslice.gui.print_dialog import PrintDialog
    from fleetslice.gui.slicing import Result

    sent = []

    class Fake:
        def status(self):
            return Status("standby", None, 0.0, ())

        def filaments(self):
            return [Filament("PETG"), Filament("PLA")]

        def upload(self, path, *, overwrite=False):
            sent.append((path.name, overwrite))
            return path.name

        def start(self, name):
            raise AssertionError("nothing may be started")

    config.save({"mini": config.Printer("moonraker", "http://10.0.0.5:7125")})
    window.device.monitor.connect_printer = lambda printer: Fake()
    gcode = tmp_path / "plate.gcode"
    gcode.write_text("G28\n")
    result = Result(gcode, None, "plate", ("#FFFFFF",), tempfile.TemporaryDirectory())
    dialog = PrintDialog(window, result, ["PLA"])
    pump(application, lambda: dialog.snapshot is not None)
    assert "Use slot" not in dialog.filament.text() and "Toolhead 2" in dialog.filament.text()
    assert not dialog.send_button.isEnabled() and "empty" in dialog.message.text()
    dialog.clear.setChecked(True)
    assert dialog.send_button.isEnabled()
    dialog.send()
    pump(application, lambda: sent)
    assert sent == [("plate.gcode", False)]
    pump(application, lambda: "Nothing has started" in dialog.message.text())
    result.discard()
    dialog.workers.deleteLater()


def test_send_and_start_asks_first_and_picks_the_slot(window, application, tmp_path, monkeypatch):
    from fleetslice import config
    from fleetslice.connectors import Status
    from fleetslice.gui import print_dialog
    from fleetslice.gui.print_dialog import PrintDialog
    from fleetslice.gui.slicing import Result

    started = []

    class Fake:
        def status(self):
            return Status("standby", None, 0.0, ())

        def filaments(self):
            return [Filament("PETG"), Filament("PLA"), Filament("PLA")]

        def upload(self, path, *, overwrite=False):
            return path.name

        def start(self, name, *, slots=None):
            started.append((name, slots))

    config.save({"mini": config.Printer("bambu", "bambu://10.0.0.5", "bblp", "1234",
                                        serial="0309CA", model="Bambu Lab P2S")})
    window.device.monitor.connect_printer = lambda printer: Fake()
    package_file = tmp_path / "plate.gcode.3mf"
    with zipfile.ZipFile(package_file, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G28\n")
    result = Result(package_file, None, "plate.gcode.3mf", ("#FFFFFF",),
                    tempfile.TemporaryDirectory())
    dialog = PrintDialog(window, result, ["PLA"], [1])
    pump(application, lambda: dialog.snapshot is not None)
    assert [dialog.slot.itemText(i) for i in range(dialog.slot.count())] == [
        "Slot 2: PLA", "Slot 3: PLA"]
    dialog.clear.setChecked(True)
    assert dialog.start_button.isEnabled()
    monkeypatch.setattr(PrintDialog, "_confirm_start", lambda self, name, slot: False)
    dialog.send(start=True)
    assert started == []  # said no: nothing was sent
    monkeypatch.setattr(PrintDialog, "_confirm_start", lambda self, name, slot: True)
    dialog.slot.setCurrentIndex(1)
    dialog.send(start=True)
    pump(application, lambda: started)
    assert started == [("plate.gcode.3mf", {1: 3})]
    assert print_dialog  # module imported for the patch above
    result.discard()
    dialog.workers.deleteLater()
