"""Bambu Lab printers on the local network: status and commands over MQTT, files over FTPS.

The printer must be in LAN Only mode, and in Developer Mode for this program to control it.
Toolheads here are the AMS slots in order, or the single external spool without an AMS.

The protocol is not published by Bambu Lab. It follows github.com/Doridian/OpenBambuAPI and
github.com/greghesp/ha-bambulab, and has not been tried on a printer.
"""

import ftplib
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fleetslice import package
from fleetslice.connectors import bambu_net
from fleetslice.connectors.base import (
    IDLE_STATES,
    Filament,
    FileOnPrinter,
    NotSent,
    PrinterError,
    Status,
    Temperature,
    Unconfirmed,
)

# Model -> where the printer finds a file uploaded to it (ha-bambulab's two forms).
FILE_URLS = {
    "bambu lab a1 mini": "file:///sdcard/",
    "bambu lab p1s": "file:///sdcard/",
    "bambu lab p2s": "ftp:///",
}
# These serve single JPEG pictures; the P2S streams video, which is not supported here.
PICTURE_MODELS = {"bambu lab a1 mini", "bambu lab p1s"}
STATES = {"IDLE": "standby", "FINISH": "complete", "PREPARE": "printing", "SLICING": "printing",
          "RUNNING": "printing", "PAUSE": "paused"}
SIGNATURE_REQUIRED = 0x20000000  # in "fun": commands from other programs are refused
AUTHORIZATION_CONTROL = 0x10  # the same in "flag3", on firmware that reports no "fun"
DEVELOPER_MODE = (
    "the printer refuses commands from other programs; turn on LAN Only mode and then "
    "Developer Mode on its screen"
)


def state_of(report: dict[str, Any]) -> str:
    """The names Moonraker uses. Anything not clearly understood is not idle."""
    state = STATES.get(str(report.get("gcode_state")).upper())
    error = report.get("print_error")
    if str(report.get("gcode_state")).upper() == "FAILED":
        # Also what a cancelled print leaves behind, once its message has gone.
        return "cancelled" if error == 0 else "error"
    if state is None:
        return "unknown"
    if state in IDLE_STATES:
        if error not in (None, 0):
            return "error"
        stage = report.get("stg_cur", -1)
        if stage not in (-1, 0, 255):
            return "busy"  # calibrating, changing filament and the like
    return state


def _job_name(report: dict[str, Any]) -> str | None:
    name = str(report.get("subtask_name") or "")
    if not name:
        name = str(report.get("gcode_file") or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name:
        return None
    return re.sub(r"(\.gcode)?(\.3mf)?$", "", name, flags=re.IGNORECASE) + package.SUFFIX


def _colour(value: object) -> str | None:
    found = re.fullmatch(r"([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?", str(value or ""))
    return f"#{found[1].upper()}" if found else None


def _held(tray: dict) -> Filament | None:
    material = str(tray.get("tray_type") or "")
    return Filament(material, _colour(tray.get("tray_color"))) if material else None


def _ams_units(ams: dict) -> list[dict]:
    """The AMS units with four slots, numbered 0 to 3; others are not used."""
    return [u for u in ams.get("ams") or [] if 0 <= int(u["id"]) < 4]


def filaments_of(report: dict[str, Any]) -> tuple[Filament | None, ...] | None:
    ams = report.get("ams")
    if not isinstance(ams, dict):
        return None
    units = _ams_units(ams)
    if not units:
        external = report.get("vt_tray")
        if not isinstance(external, dict):
            slots = report.get("vir_slot")
            external = slots[0] if isinstance(slots, list) and slots else None
        return None if external is None else (_held(external),)
    present = ams.get("tray_exist_bits")
    bits = int(present, 16) if present else None
    found: list[Filament | None] = [Filament()] * (4 * (max(int(u["id"]) for u in units) + 1))
    for unit in units:
        for tray in unit.get("tray", []):
            slot = 4 * int(unit["id"]) + int(tray["id"])
            if set(tray) == {"id"} or (bits is not None and not bits >> slot & 1):
                continue
            found[slot] = _held(tray)
    return tuple(found)


def remote_name(name: str) -> str:
    if not name.lower().endswith(package.SUFFIX):
        raise PrinterError(f"a Bambu Lab printer needs a {package.SUFFIX} file, not {name}")
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", name[: -len(package.SUFFIX)]).lstrip(".")
    return (stem or "print") + package.SUFFIX


class Bambu:
    mqtt_port = 8883
    ftp_port = 990
    camera_port = 6000
    suffixes = (package.SUFFIX,)
    connect_timeout = 10.0
    report_timeout = 10.0
    reply_timeout = 30.0
    stale_after = 60.0  # seconds of silence after which the state is asked for again

    def __init__(
        self,
        url: str,
        *,
        username: str | None = None,
        secret: str | None = None,
        serial: str | None = None,
        fingerprint: str | None = None,
        model: str | None = None,
    ) -> None:
        self.url = url
        self.host = urlsplit(url).hostname or ""
        self.code = secret or ""
        self.serial = serial or ""
        self.fingerprint = fingerprint or ""
        self.model = (model or "").casefold()
        if not self.host:
            raise PrinterError(f"invalid printer address: {url}")
        if not re.fullmatch(r"[A-Za-z0-9]{6,32}", self.serial):
            raise PrinterError("give the printer's serial number (letters and digits)")
        if not (self.code and self.code.isascii() and self.code.isprintable()
                and len(self.code) <= 32):
            raise PrinterError("give the printer's LAN access code, as its screen shows it")
        if not self.fingerprint:
            raise PrinterError("no certificate is saved for this printer; add it again")

    # Reading

    def _session(self) -> bambu_net.Session:
        return bambu_net.session(self.host, self.mqtt_port, self.serial, self.code,
                                 self.fingerprint, self.connect_timeout)

    def _report(self) -> dict[str, Any]:
        return self._session().current(self.stale_after, self.report_timeout)

    def status(self) -> Status:
        report = self._report()
        try:
            state = state_of(report)
            active = state in ("printing", "paused")
            left = report.get("mc_remaining_time")
            temperatures = tuple(
                Temperature(label, float(report[f"{key}_temper"]),
                            float(report.get(f"{key}_target_temper", 0)))
                for key, label in (("nozzle", "T0"), ("bed", "bed"))
                if f"{key}_temper" in report
            )
            return Status(
                state=state,
                filename=_job_name(report),
                progress=float(report.get("mc_percent", 0)) / 100,
                temperatures=temperatures,
                remaining=float(left) * 60 if active and left is not None else None,
                job_ref="|".join(str(report.get(key, "")) for key in (
                    "gcode_start_time", "subtask_id", "gcode_file", "mc_percent",
                    "layer_num", "total_layer_num")),
            )
        except (ValueError, TypeError) as error:
            raise PrinterError(f"{self.host} sent a status that cannot be read") from error

    def print_marker(self, status: Status) -> str:
        return f"{status.state}|{status.filename}|{status.job_ref}"

    def filaments(self) -> tuple[Filament | None, ...] | None:
        try:
            return filaments_of(self._report())
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise PrinterError(f"{self.host} sent a filament list that cannot be read") from error

    def snapshot(self) -> bytes | None:
        if self.model not in PICTURE_MODELS:
            return None
        return bambu_net.camera_frame(self.host, self.camera_port, self.code, self.fingerprint)

    # Files: nothing below publishes anything, so an upload cannot start a print.

    def upload(self, path: Path, *, overwrite: bool = False) -> str:
        name = remote_name(path.name)
        try:
            found = package.printer_model(path)
        except package.PackageError as error:
            raise PrinterError(str(error)) from error
        if found and self.model and found.casefold() != self.model:
            raise PrinterError(f"{path.name} was sliced for {found}; this printer is not one")
        ftp = bambu_net.Ftps(context=bambu_net.pinned_context(self.fingerprint))
        sending = False
        try:
            ftp.connect(self.host, self.ftp_port, timeout=60)
            ftp.login(bambu_net.USER, self.code)
            ftp.prot_p()
            if not overwrite and ftp.file_size(name) is not None:
                raise FileOnPrinter(f"{name} is already on the printer (use --overwrite)")
            with path.open("rb") as file:
                sending = True
                ftp.store(name, file)
            if ftp.file_size(name) != path.stat().st_size:
                raise Unconfirmed(f"{name} did not arrive whole; is the card or drive full?")
            return name
        except ftplib.error_perm as error:
            if str(error).startswith("530"):
                raise PrinterError(f"{self.host} refused the access code") from error
            raise PrinterError(
                f"{self.host} refused the file ({error}); is a memory card or USB drive inserted?"
            ) from error
        except (OSError, EOFError, ftplib.Error) as error:
            failure = Unconfirmed if sending else NotSent
            raise failure(f"file transfer to {self.host} failed: {error}") from error
        finally:
            ftp.close()

    # Commands

    def _fresh(self) -> tuple[bambu_net.Session, dict[str, Any]]:
        """The state as of now, from a printer that will take commands."""
        held = self._session()
        report = held.refresh(self.report_timeout)
        try:
            fun = report.get("fun")
            if fun:
                refused = int(str(fun), 16) & SIGNATURE_REQUIRED
            else:
                refused = int(report.get("flag3") or 0) & AUTHORIZATION_CONTROL
        except (ValueError, TypeError) as error:
            raise NotSent(f"{self.host} sent a status that cannot be read") from error
        if refused:
            raise NotSent(DEVELOPER_MODE)
        return held, report

    def start(self, name: str, *, slots: Mapping[int, int] | None = None) -> None:
        """Print a stored file. slots says which AMS slot (from 1) each filament number of the
        file is taken from; left out, filament n comes from slot n."""
        where = FILE_URLS.get(self.model)
        if where is None:
            raise NotSent("set the printer's model to Bambu Lab A1 mini, P1S or P2S")
        if name != remote_name(name):
            raise NotSent(f"{name} is not a file name this program uploaded")
        held, report = self._fresh()
        state = state_of(report)
        if state not in IDLE_STATES:
            raise NotSent(f"the printer is {state}, not idle")
        try:
            slots_held = filaments_of(report)
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise NotSent(f"{self.host} sent a filament list that cannot be read") from error
        if slots_held is None:
            raise NotSent("the printer did not say whether it has an AMS")
        # The same test as filaments_of, so the slot printed from is the one that was checked.
        use_ams = bool(_ams_units(report.get("ams") or {}))
        stem = name[: -len(package.SUFFIX)]
        mapping = list(range(len(slots_held))) if use_ams else [-1]
        if slots and use_ams:
            if any(not 1 <= slot <= len(slots_held) or not 1 <= wanted
                   for wanted, slot in slots.items()):
                raise NotSent("that filament slot does not exist on this printer")
            mapping = [-1] * max(slots)
            for wanted, slot in slots.items():
                mapping[wanted - 1] = slot - 1
        number = held.command("print", {
            "command": "project_file",
            "param": package.PLATE,
            "url": where + name,
            "file": name,
            "md5": "",
            "subtask_name": stem,
            "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
            "bed_type": "auto",
            "timelapse": False,
            # Both spellings are in use in the sources.
            "bed_leveling": True, "bed_levelling": True,
            "flow_cali": True,
            "vibration_cali": True,
            "layer_inspect": True,
            "use_ams": use_ams,
            # Filament n of the file comes from AMS slot n, as the queue checked it.
            "ams_mapping": mapping,
        })

        def under_way() -> bool:
            return (state_of(held.state) in ("printing", "paused")
                    and held.state.get("subtask_name") == stem)

        self._confirm(held, number, under_way, "the print started")

    def _confirm(self, held: bambu_net.Session, number: str, done, what: str) -> None:
        deadline = time.monotonic() + self.reply_timeout
        with held.changed:
            held.changed.wait_for(
                lambda: number in held.replies or done() or held.error,
                max(0.0, deadline - time.monotonic()),
            )
            reply = held.replies.pop(number, None)
            if reply is not None:
                result = str(reply.get("result", "")).lower()
                if result == "fail" or reply.get("err_code"):
                    reason = reply.get("reason") or reply.get("err_code") or result
                    raise PrinterError(f"the printer refused: {reason}")
                if result == "success":
                    return
            if done():
                return
        raise Unconfirmed(f"it is unknown whether {what}: no answer from {self.host}")

    def _control(self, command: str, allowed: tuple[str, ...], after: tuple[str, ...]) -> None:
        held, report = self._fresh()
        state = state_of(report)
        if state not in allowed:
            raise NotSent(f"the printer is {state}; nothing was sent")
        number = held.command("print", {"command": command, "param": ""}, qos=1)
        self._confirm(held, number, lambda: state_of(held.state) in after, f"{command} was done")

    def pause(self) -> None:
        self._control("pause", ("printing",), ("paused",))

    def resume(self) -> None:
        self._control("resume", ("paused",), ("printing",))

    def cancel(self) -> None:
        self._control("stop", ("printing", "paused"), ("cancelled", "standby", "error"))
