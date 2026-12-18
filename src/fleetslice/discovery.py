"""Find printers on the local network.

* Bambu Lab printers announce themselves with SSDP "NOTIFY" messages (broadcast to UDP port 2021,
  multicast to 239.255.255.250:1990) while LAN mode is available; the serial number is in USN.
* Other addresses of this computer's own /24 network (private ranges only) are asked: a Bambu Lab
  printer in LAN mode shows its serial number in its certificate on port 8883, and Klipper
  (Moonraker), OctoPrint and PrusaLink printers answer on their web API.

Nothing is sent beyond a few small GET requests and one SSDP search. Model codes of Bambu Lab
printers come from community lists; an unknown code is shown as it is.
"""

import ipaddress
import re
import socket
import ssl
import struct
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

BAMBU_MODELS = {  # DevModel.bambu.com -> the names used in Fleetslice
    "N1": "Bambu Lab A1 mini",
    "C12": "Bambu Lab P1S",
    "N7": "Bambu Lab P2S",  # not confirmed against a real P2S
}
_OTHER_BAMBU = {"N2S": "A1", "C11": "P1P", "BL-P001": "X1 Carbon", "BL-P002": "X1",
                "C13": "X1E", "O1D": "H2D"}
# The first three characters of a serial number tell the model (community lists; P2S unconfirmed).
SERIAL_PREFIXES = {"030": "Bambu Lab A1 mini", "01P": "Bambu Lab P1S", "22E": "Bambu Lab P2S"}
# A text field of 15 characters in the certificate (its length byte comes first), not a run of
# letters: the next field's first byte can itself look like a letter.
_SERIAL = re.compile(rb"[\x0c\x13]\x0f([0-9][0-9A-Z]{14})")
_SSDP = ("239.255.255.250", 1990)
_SEARCH = (b"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nMAN: \"ssdp:discover\"\r\n"
           b"MX: 2\r\nST: urn:bambulab-com:device:3dprinter:1\r\n\r\n")


@dataclass(frozen=True)
class Found:
    kind: str  # a key of connectors.CONNECTORS
    host: str
    name: str = ""
    model: str | None = None  # a name Fleetslice knows, if it could be told
    serial: str | None = None
    detail: str = ""  # shown to the person, e.g. "Bambu Lab A1 mini" or "Moonraker"

    def label(self) -> str:
        what = self.name or self.detail or self.kind
        return f"{what} ({self.host}, {self.detail or self.kind})"


def parse_notify(data: bytes, source: str) -> Found | None:
    """A Bambu Lab printer from one SSDP message, or None if it is anything else."""
    lines = data.decode("utf-8", "replace").splitlines()
    if not lines or "bambulab" not in data.decode("utf-8", "replace").lower():
        return None
    headers = {}
    for line in lines[1:]:
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()
    serial = headers.get("usn", "").upper()
    if not serial:
        return None
    host = headers.get("location") or source
    try:
        ipaddress.ip_address(host)
    except ValueError:
        host = source
    code = headers.get("devmodel.bambu.com", "")
    model = BAMBU_MODELS.get(code)
    detail = model or (f"Bambu Lab {_OTHER_BAMBU[code]}, not supported yet" if code in _OTHER_BAMBU
                       else f"Bambu Lab {code}".strip())
    return Found("bambu", host, headers.get("devname.bambu.com", ""), model, serial, detail)


def listen_bambu(seconds: float) -> list[Found]:
    """Bambu Lab printers heard announcing themselves within this many seconds."""
    sockets = []
    for port in (2021, _SSDP[1]):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.bind(("", port))
            if port == _SSDP[1]:
                join = struct.pack("4s4s", socket.inet_aton(_SSDP[0]), socket.inet_aton("0.0.0.0"))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, join)
            sock.settimeout(0.3)
        except OSError:
            sock.close()  # in use or not allowed: the other one may still work
            continue
        sockets.append(sock)
    found: dict[str, Found] = {}
    try:
        for sock in sockets:
            try:
                sock.sendto(_SEARCH, _SSDP)
            except OSError:
                pass
        end = time.monotonic() + seconds
        while time.monotonic() < end and sockets:
            for sock in sockets:
                try:
                    data, (source, _) = sock.recvfrom(4096)
                except (TimeoutError, OSError):
                    continue
                if printer := parse_notify(data, source):
                    found[printer.serial or printer.host] = printer
    finally:
        for sock in sockets:
            sock.close()
    return list(found.values())


def own_network_hosts() -> list[str]:
    """The other 253 addresses of this computer's /24 network, if it is a private one."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 9))  # picks the interface; sends nothing
        mine = ipaddress.ip_address(sock.getsockname()[0])
    except OSError:
        return []
    finally:
        sock.close()
    if not mine.is_private or mine.is_loopback or mine.is_link_local:
        return []
    network = ipaddress.ip_network(f"{mine}/24", strict=False)
    return [str(host) for host in network.hosts() if host != mine]


def _is_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def bambu_from_certificate(host: str) -> Found | None:
    """A Bambu Lab printer in LAN mode answers on port 8883 with a certificate that holds its
    serial number. Only the handshake is made: no password or message is sent."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, 8883), timeout=2) as raw:
            with context.wrap_socket(raw) as secure:
                der = secure.getpeercert(binary_form=True) or b""
    except (OSError, ValueError):
        return None
    match = _SERIAL.search(der)
    if not match:
        return None
    serial = match[1].decode("ascii")
    model = SERIAL_PREFIXES.get(serial[:3])
    return Found("bambu", host, "", model, serial, model or "Bambu Lab (model not recognised)")


def identify(host: str, client: httpx.Client, ports=(7125, 80, 5000)) -> Found | None:
    """What kind of printer server answers at host, if any. Only GET requests are sent."""
    for port in ports:
        base = f"http://{host}:{port}"
        try:
            reply = client.get(f"{base}/server/info")
            if reply.status_code == 200 and "klippy_state" in (reply.json().get("result") or {}):
                name = ""
                try:
                    info = client.get(f"{base}/printer/info").json().get("result") or {}
                    name = str(info.get("hostname") or "")
                except (httpx.HTTPError, ValueError, AttributeError):
                    pass
                return Found("moonraker", host, name, None, None, "Klipper (Moonraker)")
            reply = client.get(f"{base}/api/version")
            if reply.status_code == 200:
                data = reply.json()
                text = str(data.get("text", "")) if isinstance(data, dict) else ""
                if "octoprint" in text.lower():
                    return Found("octoprint", host, "", None, None, "OctoPrint")
                if "prusalink" in text.lower():
                    return Found("prusalink", host, str(data.get("hostname") or ""), None, None,
                                 "PrusaLink")
        except (httpx.HTTPError, ValueError, AttributeError):
            continue
    return None


def scan_network(
    hosts: list[str],
    *,
    is_open: Callable[[str, int], bool] = _is_open,
    client: httpx.Client | None = None,
    read_bambu: Callable[[str], Found | None] = bambu_from_certificate,
) -> list[Found]:
    own = client or httpx.Client(timeout=1.5, follow_redirects=False)

    def look(host: str) -> Found | None:
        if is_open(host, 8883) and (printer := read_bambu(host)):
            return printer
        ports = [port for port in (7125, 80, 5000) if is_open(host, port)]
        return identify(host, own, ports) if ports else None

    try:
        with ThreadPoolExecutor(max_workers=48) as pool:
            return [found for found in pool.map(look, hosts) if found]
    finally:
        if client is None:
            own.close()


def discover(seconds: float = 4.0) -> list[Found]:
    """Every printer that can be found now: Bambu Lab announcements, then a network scan."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        announced = pool.submit(listen_bambu, seconds)
        scanned = pool.submit(scan_network, own_network_hosts())
        found = [*announced.result(), *scanned.result()]
    seen, unique = set(), []
    for printer in found:
        if printer.host not in seen:
            seen.add(printer.host)
            unique.append(printer)
    return unique
