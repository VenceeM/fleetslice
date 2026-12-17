"""The connections to a Bambu Lab printer: pinned TLS, FTPS, MQTT and the camera socket.

A printer's certificate is issued by Bambu's own authority for its serial number, not for its
address. So it is not checked against the system's authorities: the certificate itself is
remembered when the printer is added, and no password is sent to any other.
"""

import ftplib
import hashlib
import hmac
import json
import secrets
import socket
import ssl
import struct
import threading
import time
from typing import Any

import paho.mqtt.client as mqtt

from fleetslice.connectors.base import NotSent, PrinterError, Unconfirmed

USER = "bblp"
# A report holding all of these is taken to be the whole state, not only what changed.
FULL_REPORT = ("gcode_state", "nozzle_temper", "bed_temper", "mc_percent")


class WrongCertificate(ssl.SSLError):
    """The other end is not the printer that was added."""

    def __str__(self) -> str:
        return "its certificate is not the one saved when it was added"


class _PinnedSocket(ssl.SSLSocket):
    def do_handshake(self, *args: Any, **kwargs: Any) -> None:
        super().do_handshake(*args, **kwargs)
        # Checked here so that nothing, not even the login, is sent to anyone else.
        seen = hashlib.sha256(self.getpeercert(binary_form=True) or b"").hexdigest()
        if not hmac.compare_digest(seen, self.context.pinned):
            self.close()
            raise WrongCertificate()


class _PinnedContext(ssl.SSLContext):
    sslsocket_class = _PinnedSocket
    pinned = ""


def _unchecked(context: ssl.SSLContext) -> ssl.SSLContext:
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    # ha-bambulab reports that P2S firmware 01.02 never answers a TLS 1.3 hello.
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    return context


def pinned_context(fingerprint: str) -> ssl.SSLContext:
    context = _unchecked(_PinnedContext(ssl.PROTOCOL_TLS_CLIENT))
    context.pinned = fingerprint
    return context


def read_fingerprint(host: str, port: int, serial: str, timeout: float = 10) -> str:
    """The certificate to remember for this printer. No password is sent."""
    context = _unchecked(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=serial) as secure:
                der = secure.getpeercert(binary_form=True)
    except (OSError, ValueError) as error:
        raise NotSent(
            f"cannot reach {host}: {error}. Is LAN Only mode on, and the address right?"
        ) from error
    if not der or serial.encode() not in der:
        raise PrinterError(
            f"the printer at {host} does not have the serial number {serial}; check both"
        )
    return hashlib.sha256(der).hexdigest()


class Ftps(ftplib.FTP_TLS):
    """FTP inside TLS from the first byte (port 990), which ftplib does not do itself."""

    _sock: ssl.SSLSocket | None = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value) -> None:
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):
        connection, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            # The printer's server insists that the data connection resumes the session.
            connection = self.context.wrap_socket(
                connection, server_hostname=self.host, session=self.sock.session
            )
        return connection, size

    def store(self, name: str, file) -> None:
        self.voidcmd("TYPE I")
        with self.transfercmd(f"STOR {name}") as connection:
            while block := file.read(65536):
                connection.sendall(block)
            # No TLS shutdown here: some firmware never answers it (seen by ha-bambulab).
        self.voidresp()

    def file_size(self, name: str) -> int | None:
        """None if there is no such file."""
        self.voidcmd("TYPE I")
        try:
            return self.size(name)
        except ftplib.error_perm as error:
            if str(error).startswith("550"):
                return None
            raise


class Session:
    """One MQTT connection, holding what the printer has said since it was opened.

    It is never reconnected: a lost connection is replaced by a new session, so that nothing
    queued earlier can be delivered late.
    """

    def __init__(self, host: str, port: int, serial: str, code: str, fingerprint: str) -> None:
        self.host, self.port = host, port
        self.report_topic = f"device/{serial}/report"
        self.request_topic = f"device/{serial}/request"
        self.state: dict[str, Any] = {}
        self.full = 0  # whole reports received
        self.heard = 0.0  # time.monotonic() of the last report
        self.asked = 0.0  # time.monotonic() of the last pushall
        self.replies: dict[str, dict] = {}  # sequence_id -> the printer's answer
        self.error = ""
        self.ready = False
        self.used = time.monotonic()
        self.changed = threading.Condition()
        # Answers to every program arrive here, so do not count from where others do.
        self._sequence = 100_000 + secrets.randbelow(900_000_000)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
        self.client.username_pw_set(USER, code)
        self.client.tls_set_context(pinned_context(fingerprint))
        self.client.on_connect = self._connected
        self.client.on_subscribe = self._subscribed
        self.client.on_message = self._message
        self.client.on_disconnect = self._disconnected

    def open(self, timeout: float) -> None:
        try:
            self.client.connect(self.host, self.port, keepalive=30)
        except (OSError, ValueError) as error:
            self.error = str(error)
            raise NotSent(f"cannot reach {self.host}: {error}") from error
        self.client.loop_start()
        with self.changed:
            self.changed.wait_for(lambda: self.ready or self.error, timeout)
        if not self.ready or self.error:
            self.close()
            raise NotSent(f"cannot reach {self.host}: {self.error or 'no answer'}")

    @property
    def alive(self) -> bool:
        return self.ready and not self.error

    def close(self) -> None:
        self.error = self.error or "closed"
        self.client.disconnect()
        self.client.loop_stop()

    def _fail(self, message: str) -> None:
        with self.changed:
            self.error = self.error or message
            self.changed.notify_all()

    def _connected(self, client, userdata, flags, reason, properties) -> None:
        if reason.is_failure:
            self._fail("the printer refused the access code")
        else:
            client.subscribe(self.report_topic)

    def _subscribed(self, client, userdata, mid, reasons, properties) -> None:
        if any(reason.is_failure for reason in reasons):
            self._fail("the printer refused the subscription; is the serial number right?")
            return
        with self.changed:
            self.ready = True
            self.changed.notify_all()

    def _disconnected(self, client, userdata, flags, reason, properties) -> None:
        self._fail("the connection was lost")

    def _message(self, client, userdata, message) -> None:
        try:
            report = json.loads(message.payload)["print"]
            command = report.get("command")
        except (ValueError, KeyError, TypeError, AttributeError):
            return
        with self.changed:
            if command == "push_status":
                try:
                    full = all(key in report for key in FULL_REPORT)
                    # A change report ("msg": 1) may hold all of those too, when a print
                    # begins. It must not wipe the error or filament slots already known.
                    if full and not (report.get("msg") == 1 and self.full):
                        self.state = dict(report)
                    else:
                        _merge(self.state, report)
                    self.full += full
                    self.heard = time.monotonic()
                except (TypeError, AttributeError):
                    return
            elif "sequence_id" in report:
                self.replies[str(report["sequence_id"])] = report
            self.changed.notify_all()

    def publish(self, payload: dict, *, qos: int = 0) -> None:
        if not self.alive:
            raise NotSent(f"cannot reach {self.host}: {self.error}")
        sent = self.client.publish(self.request_topic, json.dumps(payload), qos=qos)
        if sent.rc != mqtt.MQTT_ERR_SUCCESS:
            raise Unconfirmed(f"the request to {self.host} may not have been sent")

    def command(self, section: str, body: dict, *, qos: int = 0) -> str:
        """Publish a command and return the sequence_id its answer will carry."""
        with self.changed:
            self._sequence += 1
            number = str(self._sequence)
        self.publish({section: {"sequence_id": number, **body}}, qos=qos)
        return number

    def refresh(self, timeout: float) -> dict[str, Any]:
        """Ask for the whole state now and wait for it."""
        with self.changed:
            before = self.full
            self.asked = time.monotonic()
        self.command("pushing", {"command": "pushall", "version": 1, "push_target": 1})
        with self.changed:
            self.changed.wait_for(lambda: self.full > before or self.error, timeout)
            if self.full <= before:
                raise NotSent(
                    f"{self.host} sent no status: {self.error or 'is the serial number right?'}"
                )
            return dict(self.state)

    def current(self, max_age: float, timeout: float) -> dict[str, Any]:
        """The state, if recently confirmed by the printer; otherwise ask for it again."""
        with self.changed:
            if self.full and time.monotonic() - self.heard <= max_age:
                return dict(self.state)
        return self.refresh(timeout)


def _merge(state: dict, update: dict) -> None:
    """Apply a report holding only changes, as P1 and A1 printers send."""
    for key, value in update.items():
        old = state.get(key)
        if isinstance(value, dict) and isinstance(old, dict):
            state[key] = old = dict(old)
            _merge(old, value)
        elif (
            isinstance(value, list)
            and isinstance(old, list)
            and all(isinstance(item, dict) and "id" in item for item in value + old)
        ):
            items = {item["id"]: dict(item) for item in old}
            for item in value:
                if set(item) == {"id"} or item["id"] not in items:
                    items[item["id"]] = dict(item)  # only an id: the slot was emptied
                else:
                    _merge(items[item["id"]], item)
            state[key] = list(items.values())
        else:
            state[key] = value


_sessions: dict[tuple, Session] = {}
_locks: dict[tuple, threading.Lock] = {}
_registry = threading.Lock()
KEEP_UNUSED = 300.0  # seconds


def session(host: str, port: int, serial: str, code: str, fingerprint: str,
            timeout: float) -> Session:
    """The shared connection to one printer. Bambu printers allow only a few."""
    key = (host, port, serial, code, fingerprint)
    now = time.monotonic()
    with _registry:
        for other, held in list(_sessions.items()):
            if other != key and now - held.used > KEEP_UNUSED:
                _sessions.pop(other).close()
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        found = _sessions.get(key)
        if found is None or not found.alive:
            if found:
                found.close()
            found = Session(host, port, serial, code, fingerprint)
            found.open(timeout)
            _sessions[key] = found
        found.used = now
        return found


def close_all() -> None:
    with _registry:
        for held in _sessions.values():
            held.close()
        _sessions.clear()


def camera_frame(host: str, port: int, code: str, fingerprint: str, timeout: float = 10) -> bytes:
    """One JPEG from the A1 and P1 camera socket (OpenBambuAPI video.md)."""
    hello = struct.pack("<IIII32s32s", 0x40, 0x3000, 0, 0, USER.encode(), code.encode("ascii"))
    deadline = time.monotonic() + timeout

    def read(connection, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            if time.monotonic() > deadline:
                raise TimeoutError("the camera is too slow")
            block = connection.recv(min(65536, size - len(data)))
            if not block:
                raise ConnectionError("the camera closed the connection")
            data += block
        return bytes(data)

    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with pinned_context(fingerprint).wrap_socket(raw) as secure:
                secure.sendall(hello)
                size = struct.unpack_from("<I", read(secure, 16))[0]
                if not 0 < size <= 8_000_000:
                    raise PrinterError(f"{host} sent no camera picture")
                picture = read(secure, size)
    except OSError as error:
        raise PrinterError(f"cannot reach the camera of {host}: {error}") from error
    if not picture.startswith(b"\xff\xd8"):
        raise PrinterError(f"{host} sent no camera picture")
    return picture
