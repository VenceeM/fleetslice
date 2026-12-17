import httpx
import pytest

from printbridge import cli, config
from printbridge.connectors import PrinterError
from printbridge.connectors.moonraker import Moonraker


def fake_printer(files=(), upload_reply=None):
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/printer/objects/query":
            status = {
                "print_stats": {"state": "printing", "filename": "cube.gcode"},
                "virtual_sdcard": {"progress": 0.5},
                "extruder": {"temperature": 215.2, "target": 215},
                "heater_bed": {"temperature": 60.1, "target": 60},
            }
            return httpx.Response(200, json={"result": {"status": status}})
        if request.url.path == "/server/files/list":
            return httpx.Response(200, json={"result": [{"path": name} for name in files]})
        reply = upload_reply or {"item": {"path": "cube.gcode"}, "print_started": False}
        return httpx.Response(201, json=reply)

    return Moonraker("http://printer", transport=httpx.MockTransport(handle)), requests


@pytest.fixture
def gcode(tmp_path):
    path = tmp_path / "cube.gcode"
    path.write_text("G28\n")
    return path


def test_status_reports_only_heaters_the_printer_has():
    status = fake_printer()[0].status()
    assert (status.state, status.filename, status.progress) == ("printing", "cube.gcode", 0.5)
    assert [heater.name for heater in status.temperatures] == ["T0", "bed"]


def test_upload_never_asks_to_print(gcode):
    printer, requests = fake_printer()
    assert printer.upload(gcode) == "cube.gcode"
    assert b'name="print"' not in requests[-1].read()


def test_upload_keeps_existing_files(gcode):
    printer, requests = fake_printer(files=["cube.gcode"])
    with pytest.raises(PrinterError, match="already on the printer"):
        printer.upload(gcode)
    assert all(request.method == "GET" for request in requests)
    assert printer.upload(gcode, overwrite=True) == "cube.gcode"


def test_upload_warns_if_printing_started(gcode):
    reply = {"item": {"path": "cube.gcode"}, "print_started": True}
    with pytest.raises(PrinterError, match="started printing"):
        fake_printer(upload_reply=reply)[0].upload(gcode)


def test_unreachable_printer_is_a_printer_error():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(PrinterError, match="cannot reach"):
        Moonraker("http://printer", transport=httpx.MockTransport(refuse)).status()


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("10.0.0.5", ["http://10.0.0.5:7125", "http://10.0.0.5"]),
        ("u1.local:80", ["http://u1.local:80"]),
        ("http://[fe80::1]", ["http://[fe80::1]:7125", "http://[fe80::1]"]),
    ],
)
def test_candidate_urls(address, expected):
    assert cli.candidate_urls(address) == expected


def test_config_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTBRIDGE_CONFIG", str(tmp_path / "sub" / "printers.json"))
    assert config.load() == {}
    printers = {"u1": config.Printer("moonraker", "http://10.0.0.5:7125")}
    config.save(printers)
    assert config.load() == printers
