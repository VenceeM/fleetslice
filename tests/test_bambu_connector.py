"""The Bambu Lab connector and queue, against a stand-in printer on 127.0.0.1."""

import hashlib
import json
import ssl
import zipfile
from types import SimpleNamespace

import pytest
from bambu_test_cert import CERTIFICATE
from fake_bambu import CODE, PICTURE, SERIAL, FakePrinter, report

from fleetslice import automation, cli, config, fleet, print_queue
from fleetslice.connectors import (
    FileOnPrinter,
    NotSent,
    PrinterError,
    Unconfirmed,
    bambu_net,
)
from fleetslice.connectors.bambu import Bambu, filaments_of, state_of

A1 = "Bambu Lab A1 mini"


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))


@pytest.fixture
def printer(tmp_path, monkeypatch):
    fake = FakePrinter(tmp_path)
    for name in ("mqtt_port", "ftp_port", "camera_port"):
        monkeypatch.setattr(Bambu, name, getattr(fake, name))
    monkeypatch.setattr(Bambu, "report_timeout", 5.0)
    monkeypatch.setattr(Bambu, "reply_timeout", 5.0)
    yield fake
    bambu_net.close_all()
    fake.close()


def fingerprint(printer):
    return bambu_net.read_fingerprint("127.0.0.1", printer.mqtt_port, SERIAL)


def connector(printer, **changes):
    fields = {"secret": CODE, "serial": SERIAL, "model": A1} | changes
    fields.setdefault("fingerprint", fingerprint(printer))
    return Bambu("bambu://127.0.0.1", **fields)


def package_file(folder, name="cube.gcode.3mf", model=A1, plates=(1,)):
    path = folder / name
    gcode = (
        "G28\nG1 X1 E1\n; filament used [mm] = 100.0\n; filament_type = PLA\n"
        "; filament_colour = #FF0000\n; nozzle_diameter = 0.4\n"
        f"; printer_model = {model}\n"
    )
    with zipfile.ZipFile(path, "w") as archive:
        for number in plates:
            archive.writestr(f"Metadata/plate_{number}.gcode", gcode)
    return path


def test_the_certificate_is_read_without_logging_in(printer):
    assert len(fingerprint(printer)) == 64
    assert printer.logins == []
    with pytest.raises(PrinterError, match="serial number"):
        bambu_net.read_fingerprint("127.0.0.1", printer.mqtt_port, "01P00A999999999")


def test_status(printer):
    printer.report = report(gcode_state="RUNNING", subtask_name="cube", mc_percent=40,
                            mc_remaining_time=12, nozzle_temper=220.0)
    status = connector(printer).status()
    assert (status.state, status.filename) == ("printing", "cube.gcode.3mf")
    assert (status.progress, status.remaining) == (0.4, 720)
    assert [(t.name, t.actual) for t in status.temperatures] == [("T0", 220.0), ("bed", 24.0)]


@pytest.mark.parametrize("fields, state", [
    ({"gcode_state": "IDLE"}, "standby"),
    ({"gcode_state": "FINISH"}, "complete"),
    ({"gcode_state": "FAILED"}, "cancelled"),
    ({"gcode_state": "FAILED", "print_error": 50348044}, "error"),
    ({"gcode_state": "FAILED", "print_error": None}, "error"),
    ({"gcode_state": "IDLE", "print_error": 1}, "error"),
    ({"gcode_state": "IDLE", "stg_cur": 14}, "busy"),
    ({"gcode_state": "PREPARE"}, "printing"),
    ({"gcode_state": "PAUSE"}, "paused"),
    ({"gcode_state": "OFFLINE"}, "unknown"),
    ({"gcode_state": "SOMETHING NEW"}, "unknown"),
    ({"gcode_state": None}, "unknown"),
])
def test_state_names(fields, state):
    assert state_of(report(**fields)) == state


def test_changes_are_merged_and_emptied_slots_forgotten():
    trays = [{"id": "0", "tray_type": "PLA", "tray_color": "FFFFFFFF"},
             {"id": "1", "tray_type": "PETG", "tray_color": "000000FF"}]
    state = report(ams={"ams": [{"id": "0", "tray": trays}], "tray_exist_bits": "3"})
    bambu_net._merge(state, {"ams": {"ams": [{"id": "0", "tray": [{"id": "1"}]}]}})
    held = filaments_of(state)
    assert (held[0].material, held[0].colour) == ("PLA", "#FFFFFF")
    assert (held[1].material, len(held)) == (None, 4)
    assert filaments_of({}) is None
    assert filaments_of(report())[0].colour == "#FF0000"  # external spool


def test_upload_never_starts(printer, tmp_path):
    bambu = connector(printer)
    path = package_file(tmp_path, "my cube.gcode.3mf")
    assert bambu.upload(path) == "my_cube.gcode.3mf"
    assert printer.files["my_cube.gcode.3mf"] == path.read_bytes()
    assert printer.resumed == [True]
    assert printer.requests == []
    with pytest.raises(FileOnPrinter):
        bambu.upload(path)
    assert bambu.upload(path, overwrite=True)


def test_upload_refusals(printer, tmp_path):
    bambu = connector(printer)
    with pytest.raises(PrinterError, match="sliced for"):
        bambu.upload(package_file(tmp_path, model="Bambu Lab P1S"))
    with pytest.raises(print_queue.QueueError, match="one sliced plate"):
        print_queue.PrintQueue(tmp_path / "q").add(package_file(tmp_path, plates=(2,)))
    plain = tmp_path / "cube.gcode"
    plain.write_text("G28\n")
    with pytest.raises(PrinterError, match="needs a .gcode.3mf"):
        bambu.upload(plain)
    printer.short = True
    with pytest.raises(Unconfirmed, match="whole"):
        bambu.upload(package_file(tmp_path))


def test_another_certificate_gets_no_password(printer, tmp_path):
    bambu = connector(printer, fingerprint="0" * 64)
    with pytest.raises(NotSent, match="certificate"):
        bambu.status()
    with pytest.raises(NotSent, match="certificate"):
        bambu.upload(package_file(tmp_path))
    with pytest.raises(PrinterError, match="certificate"):
        bambu.snapshot()
    assert printer.logins == [] and printer.files == {}


def test_wrong_access_code(printer, tmp_path):
    bambu = connector(printer, secret="87654321")
    with pytest.raises(NotSent, match="access code") as error:
        bambu.status()
    assert "87654321" not in str(error.value)
    with pytest.raises(PrinterError, match="access code"):
        bambu.upload(package_file(tmp_path))


def test_start(printer):
    connector(printer).start("cube.gcode.3mf")
    (sent,) = printer.commands()
    assert sent["command"] == "project_file"
    assert sent["url"] == "file:///sdcard/cube.gcode.3mf"
    assert sent["param"] == "Metadata/plate_1.gcode"
    assert (sent["use_ams"], sent["subtask_name"]) == (False, "cube")


def test_start_on_a_p2s_with_an_ams(printer):
    trays = [{"id": str(n), "tray_type": "PLA"} for n in range(4)]
    printer.report = report(ams={"ams": [{"id": "0", "tray": trays}], "tray_exist_bits": "f"})
    connector(printer, model="Bambu Lab P2S").start("cube.gcode.3mf")
    (sent,) = printer.commands()
    assert sent["url"] == "ftp:///cube.gcode.3mf"
    assert (sent["use_ams"], sent["ams_mapping"]) == (True, [0, 1, 2, 3])


def test_start_takes_a_chosen_slot_for_the_files_filament(printer):
    trays = [{"id": str(n), "tray_type": "PETG" if n == 0 else "PLA"} for n in range(4)]
    printer.report = report(ams={"ams": [{"id": "0", "tray": trays}], "tray_exist_bits": "f"})
    connector(printer, model="Bambu Lab P2S").start("cube.gcode.3mf", slots={1: 2})
    (sent,) = printer.commands()
    assert sent["ams_mapping"] == [1]  # the file's only filament comes from slot 2
    printer.report = report(ams={"ams": [{"id": "0", "tray": trays}], "tray_exist_bits": "f"})
    with pytest.raises(NotSent, match="does not exist"):
        connector(printer, model="Bambu Lab P2S").start("cube.gcode.3mf", slots={1: 9})
    assert len(printer.commands()) == 1  # only the first start was sent


@pytest.mark.parametrize("fields, why", [
    ({"gcode_state": "RUNNING"}, "not idle"),
    ({"gcode_state": "WHAT"}, "not idle"),
    ({"fun": "3EC1AFFF9CFF"}, "Developer Mode"),
    ({"fun": "", "flag3": 0x10}, "Developer Mode"),
])
def test_start_sends_nothing_when_it_should_not(printer, fields, why):
    printer.report = report(**fields)
    with pytest.raises(NotSent, match=why):
        connector(printer).start("cube.gcode.3mf")
    assert printer.commands() == []


def test_start_refused_or_unanswered(printer, monkeypatch):
    bambu = connector(printer)
    printer.answer = "fail"
    with pytest.raises(PrinterError, match="refused"):
        bambu.start("cube.gcode.3mf")
    printer.answer = None
    monkeypatch.setattr(Bambu, "reply_timeout", 0.3)
    with pytest.raises(Unconfirmed):
        bambu.start("cube.gcode.3mf")
    assert len(printer.commands()) == 2  # neither was repeated


def test_pause_resume_cancel(printer):
    printer.report = report(gcode_state="RUNNING")
    bambu = connector(printer)
    bambu.pause()
    bambu.resume()
    bambu.cancel()
    assert [c["command"] for c in printer.commands()] == ["pause", "resume", "stop"]
    with pytest.raises(NotSent):
        bambu.pause()


def test_one_connection_is_shared_and_not_asked_again(printer):
    first = connector(printer)
    first.status()
    connector(printer).status()
    assert printer.logins == [CODE]
    assert len(printer.requests) == 1


def test_camera(printer):
    assert connector(printer).snapshot() == PICTURE
    assert connector(printer, model="Bambu Lab P2S").snapshot() is None


def test_add_saves_the_certificate_and_keeps_the_code_private(printer, monkeypatch, capsys):
    monkeypatch.setenv("FLEETSLICE_ACCESS_CODE", CODE)
    arguments = ["add", "a1", "127.0.0.1", "--kind", "bambu", "--serial", SERIAL, "--model", A1]
    assert cli.main(arguments) == 0
    saved = config.load()["a1"]
    der = ssl.PEM_cert_to_DER_cert(CERTIFICATE)
    assert saved.fingerprint == hashlib.sha256(der).hexdigest()
    assert (saved.url, saved.serial, saved.secret) == ("bambu://127.0.0.1", SERIAL, CODE)
    assert CODE not in capsys.readouterr().out + repr(saved)
    with pytest.raises(PrinterError):
        automation.candidate_urls("127.0.0.1:8883", "bambu")


def test_queue_stages_then_starts(printer, tmp_path):
    automation.add_printer("a1", "127.0.0.1", "bambu", secret=CODE, serial=SERIAL, model=A1)
    config.update("a1", nozzles=(0.4,), auto_start=True)
    queue = print_queue.PrintQueue(tmp_path / "queue")
    job = queue.add(package_file(tmp_path))
    assert (job.model, job.tools[0].material) == (A1, "PLA")
    with print_queue.Dispatcher(queue) as dispatcher:
        dispatcher.tick()
        dispatcher.wait()
        assert printer.commands() == []  # staged: the bed is not marked clear
        queue.mark_bed_clear("a1")
        dispatcher.tick()
        dispatcher.wait()
        dispatcher.tick()
    (sent,) = printer.commands()
    assert sent["file"].endswith(".gcode.3mf") and sent["file"] in printer.files
    assert queue.read().runs[0].state == "printing"


def test_queue_refuses_other_models_and_kinds(tmp_path):
    queue = print_queue.PrintQueue(tmp_path / "queue")
    path = package_file(tmp_path)
    with pytest.raises(print_queue.QueueError, match="cannot be overridden"):
        queue.add(path, model="Bambu Lab P1S")
    job = queue.add(path)

    def seen(kind, model):
        made = config.Printer(kind, "http://x", model=model, nozzles=(0.4,))
        return fleet.Snapshot("x", made)

    assert "needs a" in print_queue.incompatibility(job, seen("bambu", "Bambu Lab P1S"))
    assert "Bambu Lab printer" in print_queue.incompatibility(job, seen("moonraker", A1))
    queue.remove(job.id)
    assert list(queue.files.iterdir()) == []


def test_an_ams_that_is_not_checked_is_not_printed_from(printer):
    """An AMS HT (unit 128) is not listed, so the external spool is what gets used."""
    printer.state = report(
        ams={"ams": [{"id": "128", "tray": [{"id": "0", "tray_type": "PA"}]}]},
        vt_tray={"tray_type": "PLA"},
    )
    held = connector(printer)
    assert [f.material for f in held.filaments()] == ["PLA"]
    held.start("cube.gcode.3mf")
    sent = printer.commands()[-1]
    assert (sent["use_ams"], sent["ams_mapping"]) == (False, [-1])


def test_a_change_report_does_not_wipe_what_is_known():
    held = bambu_net.Session("127.0.0.1", 1, SERIAL, CODE, "")

    def say(**fields):
        payload = json.dumps({"print": {"command": "push_status", **fields}}).encode()
        held._message(None, None, SimpleNamespace(payload=payload))

    whole = dict.fromkeys(bambu_net.FULL_REPORT, 0)
    say(**whole, print_error=5, msg=0)
    say(**whole, msg=1)
    assert held.state["print_error"] == 5 and held.full == 2
