import json
import os
import re

import httpx
import pytest

from printbridge import cli, config
from printbridge.connectors import FileOnPrinter, PrinterError, PrintStarted
from printbridge.connectors.moonraker import Moonraker
from printbridge.connectors.octoprint import OctoPrint
from printbridge.connectors.prusalink import PrusaLink

KEY = "s3cret-key"
CHALLENGE = {"WWW-Authenticate": 'Digest realm="Printer", nonce="abc", qop="auth"'}


@pytest.fixture
def gcode(tmp_path):
    path = tmp_path / "my cube#1.gcode"
    path.write_bytes(b"G28\n" * 40000)
    return path


def prusa(exists=False, put_status=201, expire_nonce=False):
    requests = []
    challenged = []

    def handle(request):
        request.read()
        requests.append(request)
        if "Authorization" not in request.headers:
            return httpx.Response(401, headers=CHALLENGE)
        path = request.url.path
        if path == "/api/v1/status":
            printer = {"state": "FINISHED", "temp_nozzle": 30.5, "target_nozzle": 0}
            return httpx.Response(200, json={"printer": printer, "job": {"progress": 50}})
        if path == "/api/v1/job":
            return httpx.Response(200, json={"file": {"display_name": "cube.gcode"}})
        if path == "/api/v1/storage":
            storages = [
                {"path": "/local", "available": True, "read_only": True},
                {"path": "/usb/", "available": True},
            ]
            return httpx.Response(200, json={"storage_list": storages})
        if request.method == "HEAD":
            return httpx.Response(200 if exists else 404)
        if expire_nonce and not challenged:
            challenged.append(True)
            return httpx.Response(401, headers=CHALLENGE)
        return httpx.Response(put_status)

    transport = httpx.MockTransport(handle)
    return PrusaLink("http://printer", secret=KEY, transport=transport), requests


def test_prusalink_status():
    status = prusa()[0].status()
    assert (status.state, status.filename, status.progress) == ("complete", "cube.gcode", 0.5)
    assert [(t.name, t.actual) for t in status.temperatures] == [("T0", 30.5)]


@pytest.mark.parametrize("expire_nonce", [False, True])
def test_prusalink_upload_sends_whole_file_without_printing(gcode, expire_nonce):
    printer, requests = prusa(expire_nonce=expire_nonce)
    assert printer.upload(gcode) == gcode.name
    put = requests[-1]
    assert put.method == "PUT"
    assert put.url.raw_path == b"/api/v1/files/usb/my%20cube%231.gcode"
    assert put.headers["Print-After-Upload"] == "?0"
    assert put.headers["Overwrite"] == "?0"
    assert "Transfer-Encoding" not in put.headers
    assert put.content == gcode.read_bytes()
    assert 'username="maker"' in put.headers["Authorization"]
    assert all(KEY not in value for r in requests for value in r.headers.values())


def test_prusalink_keeps_existing_files(gcode):
    printer, requests = prusa(exists=True)
    with pytest.raises(FileOnPrinter):
        printer.upload(gcode)
    assert all(r.method != "PUT" for r in requests)
    printer.upload(gcode, overwrite=True)
    assert requests[-1].headers["Overwrite"] == "?1"


def test_prusalink_conflict(gcode):
    with pytest.raises(FileOnPrinter):
        prusa(put_status=409)[0].upload(gcode)
    with pytest.raises(PrinterError, match="cannot replace"):
        prusa(put_status=409)[0].upload(gcode, overwrite=True)


def octo(files=(), reply=None, printer_status=200):
    requests = []

    def handle(request):
        request.read()
        requests.append(request)
        path = request.url.path
        if path == "/api/job":
            return httpx.Response(
                200,
                json={
                    "state": "Printing from SD",
                    "job": {"file": {"name": "cube.gcode"}},
                    "progress": {"completion": 25.0},
                },
            )
        if path == "/api/printer":
            temperature = {
                "tool0": {"actual": 200.0, "target": 210.0},
                "bed": {"actual": 55.0, "target": 60.0},
            }
            return httpx.Response(printer_status, json={"temperature": temperature})
        if request.method == "GET":
            return httpx.Response(200, json={"files": [{"name": name} for name in files]})
        name = re.search(rb'filename="([^"]+)"', request.content).group(1).decode()
        return httpx.Response(201, json=reply or {"files": {"local": {"name": name}}})

    return OctoPrint("http://octo", secret=KEY, transport=httpx.MockTransport(handle)), requests


def test_octoprint_status():
    status = octo()[0].status()
    assert (status.state, status.filename, status.progress) == ("printing", "cube.gcode", 0.25)
    assert [t.name for t in status.temperatures] == ["T0", "bed"]
    assert octo(printer_status=409)[0].status().temperatures == ()


def test_octoprint_upload_uses_key_and_never_prints(gcode):
    printer, requests = octo()
    assert printer.upload(gcode) == "my_cube_1.gcode"
    post = requests[-1]
    assert post.headers["X-Api-Key"] == KEY
    assert b'name="print"' not in post.content and b'name="select"' not in post.content
    assert gcode.read_bytes() in post.content


def test_octoprint_checks_the_name_it_will_store(gcode):
    printer, requests = octo(files=["My_Cube_1.gcode"])
    with pytest.raises(FileOnPrinter):
        printer.upload(gcode)
    assert all(r.method == "GET" for r in requests)
    printer.upload(gcode, overwrite=True)


def test_octoprint_warns_if_printing_started(gcode):
    with pytest.raises(PrintStarted):
        octo(reply={"effectivePrint": True})[0].upload(gcode)


@pytest.mark.parametrize("kind", [Moonraker, OctoPrint, PrusaLink])
def test_redirects_are_not_followed(kind):
    hosts = []

    def handle(request):
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": "http://elsewhere/"})

    with pytest.raises(PrinterError, match="redirect") as error:
        kind("http://printer", secret=KEY, transport=httpx.MockTransport(handle)).status()
    assert hosts == ["printer"]
    assert KEY not in str(error.value)


def test_bad_key_is_rejected_without_quoting_it():
    with pytest.raises(PrinterError) as error:
        OctoPrint("http://octo", secret=f"{KEY}\nX: y")
    assert KEY not in str(error.value)


def test_secret_is_saved_privately_and_old_configs_load(tmp_path, monkeypatch):
    path = tmp_path / "printers.json"
    monkeypatch.setenv("PRINTBRIDGE_CONFIG", str(path))
    path.write_text(json.dumps({"u1": {"kind": "moonraker", "url": "http://u1:7125"}}))
    assert config.load()["u1"].secret is None
    printers = config.load() | {"o": config.Printer("octoprint", "http://o", secret=KEY)}
    config.save(printers)
    assert config.load() == printers
    assert KEY not in repr(printers)
    assert json.loads(path.read_text())["u1"] == {"kind": "moonraker", "url": "http://u1:7125"}
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["printers.json"]


def test_list_does_not_show_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PRINTBRIDGE_CONFIG", str(tmp_path / "printers.json"))
    config.save({"o": config.Printer("octoprint", "http://o", secret=KEY)})
    assert cli.main(["list"]) == 0
    assert KEY not in capsys.readouterr().out


def test_address_may_not_carry_a_password(capsys):
    assert cli.main(["add", "o", f"http://me:{KEY}@host", "--kind", "octoprint"]) == 1
    assert KEY not in capsys.readouterr().err
