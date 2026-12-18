"""Finding printers on the network, without a network."""

import httpx

from fleetslice import discovery

NOTIFY = (
    b"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nServer: UPnP/1.0\r\n"
    b"Location: 192.168.1.50\r\nNT: urn:bambulab-com:device:3dprinter:1\r\nUSN: 0309da123456789\r\n"
    b"DevModel.bambu.com: N1\r\nDevName.bambu.com: Desk mini\r\nDevConnect.bambu.com: lan\r\n\r\n"
)


def test_a_bambu_announcement_gives_serial_address_and_model():
    found = discovery.parse_notify(NOTIFY, "192.168.1.50")
    assert (found.kind, found.host, found.serial) == ("bambu", "192.168.1.50", "0309DA123456789")
    assert found.model == "Bambu Lab A1 mini" and found.name == "Desk mini"


def test_other_announcements_and_unknown_models_are_handled():
    assert discovery.parse_notify(b"NOTIFY * HTTP/1.1\r\nUSN: uuid:tv\r\n\r\n", "10.0.0.2") is None
    assert discovery.parse_notify(b"", "10.0.0.2") is None
    odd = discovery.parse_notify(NOTIFY.replace(b"N1", b"ZZ9"), "192.168.1.50")
    assert odd.model is None and "ZZ9" in odd.detail
    unsupported = discovery.parse_notify(NOTIFY.replace(b"N1", b"N2S"), "192.168.1.50")
    assert unsupported.model is None and "not supported" in unsupported.detail
    # A location that is not an address falls back to where the message came from.
    moved = discovery.parse_notify(NOTIFY.replace(b"192.168.1.50", b"printer.local"), "10.0.0.9")
    assert moved.host == "10.0.0.9"


def _web(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        body = routes.get((request.url.host, request.url.port or 80, request.url.path))
        return httpx.Response(200, json=body) if body is not None else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_each_kind_of_printer_server_is_recognised():
    routes = {
        ("10.0.0.5", 7125, "/server/info"): {"result": {"klippy_state": "ready"}},
        ("10.0.0.5", 7125, "/printer/info"): {"result": {"hostname": "u1"}},
        ("10.0.0.6", 5000, "/api/version"): {"api": "0.1", "text": "OctoPrint 1.10"},
        ("10.0.0.7", 80, "/api/version"): {"text": "PrusaLink", "hostname": "mk4"},
        ("10.0.0.8", 80, "/api/version"): {"text": "Some other server"},
    }
    open_ports = {("10.0.0.5", 7125), ("10.0.0.6", 5000), ("10.0.0.7", 80), ("10.0.0.8", 80)}
    found = discovery.scan_network(
        [f"10.0.0.{n}" for n in range(1, 10)],
        is_open=lambda host, port: (host, port) in open_ports,
        client=_web(routes),
    )
    assert sorted((f.kind, f.host, f.name) for f in found) == [
        ("moonraker", "10.0.0.5", "u1"), ("octoprint", "10.0.0.6", ""),
        ("prusalink", "10.0.0.7", "mk4"),
    ]


def test_a_server_that_fails_is_skipped_not_fatal():
    def broken(request):
        raise httpx.ConnectError("refused")

    client = httpx.Client(transport=httpx.MockTransport(broken))
    assert discovery.identify("10.0.0.5", client) is None


def test_only_private_networks_are_scanned(monkeypatch):
    class Sock:
        def __init__(self, ip):
            self.ip = ip

        def connect(self, _):
            pass

        def getsockname(self):
            return (self.ip, 1)

        def close(self):
            pass

    for ip, count in (("192.168.1.20", 253), ("8.8.8.8", 0), ("169.254.3.3", 0)):
        monkeypatch.setattr(discovery.socket, "socket", lambda *_, ip=ip: Sock(ip))
        assert len(discovery.own_network_hosts()) == count


def test_a_bambu_in_lan_mode_is_found_by_its_certificate(monkeypatch):
    class Secure:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def getpeercert(self, binary_form=False):
            return b"0\x82CN\x0c\x0f03019A123456789 more"

    class Context:
        check_hostname = verify_mode = None

        def wrap_socket(self, raw):
            return Secure()

    class Raw(Secure):
        pass

    monkeypatch.setattr(discovery.ssl, "SSLContext", lambda *_: Context())
    monkeypatch.setattr(discovery.socket, "create_connection", lambda *a, **k: Raw())
    found = discovery.bambu_from_certificate("192.168.1.50")
    assert (found.serial, found.model) == ("03019A123456789", "Bambu Lab A1 mini")
    # As in a real certificate: the next field's tag byte ("0") follows the serial directly.
    monkeypatch.setattr(Secure, "getpeercert",
                        lambda self, binary_form=False: b"\x0c\x0f0309CA4718002480\x82")
    assert discovery.bambu_from_certificate("192.168.1.50").serial == "0309CA471800248"
    monkeypatch.setattr(Secure, "getpeercert", lambda self, binary_form=False: b"no serial here")
    assert discovery.bambu_from_certificate("192.168.1.50") is None
