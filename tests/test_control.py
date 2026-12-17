"""Print control, extra status and cameras, against stand-in servers."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from printbridge.connectors import Filament, NotSent, PrinterError, Unconfirmed
from printbridge.connectors.moonraker import Moonraker
from printbridge.connectors.octoprint import OctoPrint
from printbridge.connectors.prusalink import PrusaLink

JPEG = {"Content-Type": "image/jpeg"}


def connector(kind, handle, url="http://printer", secret="k3y"):
    requests = []

    def record(request):
        request.read()
        requests.append(request)
        return handle(request)

    return kind(url, secret=secret, transport=httpx.MockTransport(record)), requests


def sent(requests):
    return [(r.method, r.url.raw_path.decode()) for r in requests]


def test_moonraker_control():
    printer, requests = connector(Moonraker, lambda r: httpx.Response(200, json={"result": "ok"}))
    printer.start("a b.gcode")
    printer.pause()
    printer.resume()
    printer.cancel()
    assert sent(requests) == [
        ("POST", "/printer/print/start?filename=a+b.gcode"),
        ("POST", "/printer/print/pause"),
        ("POST", "/printer/print/resume"),
        ("POST", "/printer/print/cancel"),
    ]


def test_octoprint_control():
    printer, requests = connector(OctoPrint, lambda r: httpx.Response(204))
    printer.start("a.gcode")
    printer.pause()
    printer.resume()
    printer.cancel()
    assert [(r.url.path, json.loads(r.content)) for r in requests] == [
        ("/api/files/local/a.gcode", {"command": "select", "print": True}),
        ("/api/job", {"command": "pause", "action": "pause"}),
        ("/api/job", {"command": "pause", "action": "resume"}),
        ("/api/job", {"command": "cancel"}),
    ]


def test_prusalink_control():
    def handle(request):
        if request.url.path == "/api/v1/storage":
            return httpx.Response(200, json={"storage_list": [{"path": "/usb", "available": True}]})
        if request.url.path == "/api/v1/job":
            return httpx.Response(200, json={"id": 7})
        return httpx.Response(204)

    printer, requests = connector(PrusaLink, handle)
    printer.start("a.gcode")
    printer.pause()
    printer.resume()
    printer.cancel()
    assert [s for s in sent(requests) if s[0] != "GET"] == [
        ("POST", "/api/v1/files/usb/a.gcode"),
        ("PUT", "/api/v1/job/7/pause"),
        ("PUT", "/api/v1/job/7/resume"),
        ("DELETE", "/api/v1/job/7"),
    ]


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (httpx.ConnectError, NotSent),
        (httpx.ConnectTimeout, NotSent),
        (httpx.ReadTimeout, Unconfirmed),
        (httpx.RemoteProtocolError, Unconfirmed),
        (502, Unconfirmed),
        (409, PrinterError),
    ],
)
def test_failures_say_whether_the_command_may_have_run(failure, expected):
    def handle(request):
        if isinstance(failure, int):
            return httpx.Response(failure)
        raise failure("x", request=request)

    with pytest.raises(PrinterError) as error:
        connector(Moonraker, handle)[0].start("a.gcode")
    assert type(error.value) is expected


def moonraker_objects(**objects):
    def handle(request):
        if request.url.path == "/server/files/metadata":
            return httpx.Response(200, json={"result": {"estimated_time": 1000.0}})
        if request.url.path == "/server/history/list":
            return httpx.Response(200, json={"result": {"jobs": [{"job_id": "0001"}]}})
        return httpx.Response(200, json={"result": {"status": objects}})

    return connector(Moonraker, handle)[0]


def test_moonraker_remaining_time_and_marker():
    job = {"state": "printing", "filename": "a.gcode", "print_duration": 300, "total_duration": 320}
    printer = moonraker_objects(print_stats=job)
    status = printer.status()
    assert status.remaining == 700
    assert printer.print_marker(status) == "printing|a.gcode|320|0001"


@pytest.mark.parametrize(
    ("objects", "expected"),
    [
        ({"webhooks": {"state": "shutdown"}}, "error"),
        ({"webhooks": {"state": "startup"}}, "unknown"),
        ({"idle_timeout": {"state": "Printing"}}, "busy"),
        ({"pause_resume": {"is_paused": True}}, "paused"),
        ({"idle_timeout": {"state": "Ready"}}, "standby"),
    ],
)
def test_moonraker_is_not_idle_unless_klipper_is(objects, expected):
    printer = moonraker_objects(print_stats={"state": "standby"}, **objects)
    assert printer.status().state == expected


def test_u1_filaments():
    task = {
        "filament_type": ["PLA", "PETG", "NONE", "PLA"],
        "filament_sub_type": ["Basic", "CF", "NONE", "NONE"],
        "filament_color_rgba": ["ff0000FF", "000000FF", "FFFFFFFF", "FFFFFFFF"],
        "filament_exist": [True, True, True, False],
        "extruder_map_table": [0, 1, 2, 3, 0, 0],
    }
    assert moonraker_objects(print_task_config=task).filaments() == (
        Filament("PLA", "#FF0000"),
        Filament("PETG-CF", "#000000"),
        None,
        Filament(),
    )
    task["extruder_map_table"] = [1, 1, 2, 3]  # T0 is redirected, so it is not usable
    assert moonraker_objects(print_task_config=task).filaments()[0] == Filament()
    assert moonraker_objects().filaments() is None


def test_octoprint_completion_and_time_left():
    job = {
        "state": "Operational",
        "job": {"file": {"name": "a.gcode"}},
        "progress": {"completion": 100.0, "printTimeLeft": 0, "printTime": 50},
    }

    def handle(request):
        if request.url.path == "/api/job":
            return httpx.Response(200, json=job)
        return httpx.Response(409)

    status = connector(OctoPrint, handle)[0].status()
    assert (status.state, status.remaining) == ("complete", 0)


@pytest.mark.parametrize(
    ("address", "host", "with_key"),
    [
        ("/webcam/?action=snapshot", "printer", True),
        ("http://printer:8080/snap", "printer", False),
        ("http://elsewhere/snap", None, False),
        ("file:///etc/passwd", None, False),
    ],
)
def test_snapshot_stays_on_the_printer(address, host, with_key):
    def handle(request):
        if request.url.path == "/api/settings":
            return httpx.Response(200, json={"webcam": {"snapshotUrl": address}})
        return httpx.Response(200, content=b"jpeg", headers=JPEG)

    printer, requests = connector(OctoPrint, handle)
    assert printer.snapshot() == (b"jpeg" if host else None)
    if host:
        assert requests[-1].url.host == host
        assert ("X-Api-Key" in requests[-1].headers) is with_key
    else:
        assert len(requests) == 1


def test_moonraker_and_prusalink_snapshots():
    def handle(request):
        if request.url.path == "/server/webcams/list":
            camera = {"enabled": True, "snapshot_url": "/webcam/?action=snapshot"}
            return httpx.Response(200, json={"result": {"webcams": [camera]}})
        return httpx.Response(200, content=b"jpeg", headers=JPEG)

    printer, requests = connector(Moonraker, handle, url="http://printer:7125")
    assert printer.snapshot() == b"jpeg"
    assert str(requests[-1].url) == "http://printer/webcam/?action=snapshot"
    assert connector(PrusaLink, handle)[0].snapshot() == b"jpeg"
    assert connector(PrusaLink, lambda r: httpx.Response(204))[0].snapshot() is None


def test_start_and_timeout_over_a_real_socket():
    """A local server that accepts the start and then never answers."""
    release = threading.Event()
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.path)
            release.wait(10)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        printer = Moonraker(f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(Unconfirmed):
            printer._send("POST", "/printer/print/start", timeout=0.3)
        assert seen == ["/printer/print/start"]
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join()
