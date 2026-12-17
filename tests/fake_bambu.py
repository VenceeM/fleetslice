"""A stand-in Bambu Lab printer on 127.0.0.1: MQTT, FTPS and camera, each inside TLS."""

import contextlib
import json
import socket
import ssl
import struct
import threading

from bambu_test_cert import CERTIFICATE, KEY

SERIAL = "01P00A000000001"
CODE = "12345678"
PICTURE = b"\xff\xd8picture\xff\xd9"


def report(**changes):
    return {
        "gcode_state": "IDLE", "print_error": 0, "stg_cur": -1, "fun": "3EC18FFF9CFF",
        "nozzle_temper": 25.0, "nozzle_target_temper": 0.0, "bed_temper": 24.0,
        "bed_target_temper": 0.0, "mc_percent": 0, "mc_remaining_time": 0, "subtask_name": "",
        "ams": {"ams": [], "tray_exist_bits": "0"},
        "vt_tray": {"id": "254", "tray_type": "PLA", "tray_color": "FF0000FF"},
    } | changes


class FakePrinter:
    def __init__(self, folder):
        (folder / "cert.pem").write_text(CERTIFICATE)
        (folder / "key.pem").write_text(KEY)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(folder / "cert.pem", folder / "key.pem")
        self.report = report()
        self.files = {}
        self.requests = []  # MQTT requests
        self.logins = []  # passwords received, by any of the three servers
        self.resumed = []  # whether each FTP data connection resumed the TLS session
        self.answer = "success"  # to commands; None stays silent
        self.short = False  # store only part of an uploaded file
        self._open = []
        self.mqtt_port = self._serve(self._mqtt)
        self.ftp_port = self._serve(self._ftp)
        self.camera_port = self._serve(self._camera)

    def close(self):
        for item in self._open:
            with contextlib.suppress(OSError):
                item.shutdown(socket.SHUT_RDWR)
            item.close()

    def _serve(self, handle):
        listener = socket.create_server(("127.0.0.1", 0))
        self._open.append(listener)

        def client(raw):
            # A client may hang up halfway through a packet.
            with contextlib.suppress(OSError, ValueError, EOFError, IndexError, struct.error):
                with self.context.wrap_socket(raw, server_side=True) as secure:
                    self._open.append(secure)
                    handle(secure)

        def accept():
            with contextlib.suppress(OSError):
                while True:
                    raw, _ = listener.accept()
                    threading.Thread(target=client, args=(raw,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        return listener.getsockname()[1]

    # MQTT 3.1.1, as much as one client needs

    def _mqtt(self, connection):
        stream = connection.makefile("rb")

        def text(data):
            size = struct.unpack_from(">H", data)[0]
            return data[2 : 2 + size], data[2 + size :]

        def send(kind, body):
            size, length = len(body), bytearray()
            while True:
                size, byte = divmod(size, 128)
                length.append(byte | (128 if size else 0))
                if not size:
                    break
            connection.sendall(bytes([kind]) + length + body)

        def publish(payload):
            topic = f"device/{SERIAL}/report".encode()
            body = struct.pack(">H", len(topic)) + topic + json.dumps({"print": payload}).encode()
            send(0x30, body)

        while first := stream.read(1):
            size = shift = 0
            while True:
                byte = stream.read(1)[0]
                size |= (byte & 127) << shift
                shift += 7
                if byte < 128:
                    break
            body = stream.read(size)
            kind = first[0] >> 4
            if kind == 1:  # CONNECT: protocol name, level, flags, keep alive, id, user, password
                rest = text(body)[1][4:]
                rest = text(rest)[1]
                _, rest = text(rest)
                password = text(rest)[0].decode()
                self.logins.append(password)
                send(0x20, bytes([0, 0 if password == CODE else 5]))
            elif kind == 8:  # SUBSCRIBE
                send(0x90, body[:2] + b"\x00")
            elif kind == 3:  # PUBLISH
                _, rest = text(body)
                if first[0] & 6:
                    send(0x40, rest[:2])
                    rest = rest[2:]
                self._request(json.loads(rest), publish)
            elif kind == 12:
                send(0xD0, b"")
            elif kind == 14:
                return

    def _request(self, message, publish):
        self.requests.append(message)
        if "pushing" in message:
            publish({"command": "push_status"} | self.report)
            return
        request = message["print"]
        if self.answer is None:
            return
        publish({"command": request["command"], "sequence_id": request["sequence_id"],
                 "result": self.answer})
        if self.answer != "success":
            return
        change = {
            "project_file": {"gcode_state": "PREPARE",
                             "subtask_name": request.get("subtask_name", "")},
            "pause": {"gcode_state": "PAUSE"},
            "resume": {"gcode_state": "RUNNING"},
            "stop": {"gcode_state": "FAILED"},
        }[request["command"]]
        self.report |= change
        publish({"command": "push_status", "msg": 1} | change)

    def commands(self):
        return [m["print"] for m in self.requests if "print" in m]

    # Implicit FTPS

    def _ftp(self, control):
        stream = control.makefile("rb")

        def say(line):
            control.sendall(f"{line}\r\n".encode())

        say("220 ready")
        data = None
        while line := stream.readline():
            verb, _, argument = line.decode().rstrip("\r\n").partition(" ")
            if verb == "USER":
                say("331 password")
            elif verb == "PASS":
                self.logins.append(argument)
                say("230 in" if argument == CODE else "530 no")
            elif verb in ("PBSZ", "PROT", "TYPE"):
                say("200 ok")
            elif verb == "SIZE":
                found = self.files.get(argument)
                say("550 none" if found is None else f"213 {len(found)}")
            elif verb == "PASV":
                data = socket.create_server(("127.0.0.1", 0))
                data.settimeout(10)
                port = data.getsockname()[1]
                say(f"227 passive (127,0,0,1,{port >> 8},{port & 255})")
            elif verb == "STOR":
                say("150 send")
                raw, _ = data.accept()
                received = bytearray()
                with self.context.wrap_socket(raw, server_side=True) as secure:
                    self.resumed.append(secure.session_reused)
                    while block := secure.recv(65536):
                        received += block
                data.close()
                self.files[argument] = bytes(received[:10] if self.short else received)
                say("226 stored")
            elif verb == "QUIT":
                say("221 bye")
                return
            else:
                say("502 unknown")

    def _camera(self, connection):
        hello = b""
        while len(hello) < 80 and (block := connection.recv(80 - len(hello))):
            hello += block
        password = hello[48:80].rstrip(b"\0").decode()
        self.logins.append(password)
        if password == CODE:
            connection.sendall(struct.pack("<IIII", len(PICTURE), 0, 1, 0) + PICTURE)
