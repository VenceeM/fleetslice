"""Printers driven by OctoPrint, using an API key."""

import re
from pathlib import Path

import httpx

from printbridge.connectors.base import (
    FileOnPrinter,
    PrinterError,
    PrintStarted,
    Status,
    Temperature,
)
from printbridge.connectors.http import HttpConnector, header_secret


def safe_name(name: str) -> str:
    """A name OctoPrint stores unchanged, so the existing-file check matches what it writes."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", name).lstrip(".")


def plain_state(text: str) -> str:
    """Map OctoPrint's state text onto the names Moonraker uses."""
    state = text.lower()
    if state == "operational":
        return "standby"
    for prefix, name in (("printing", "printing"), ("paus", "paused"), ("error", "error")):
        if state.startswith(prefix):
            return name
    return state


class OctoPrint(HttpConnector):
    def __init__(
        self,
        url: str,
        *,
        username: str | None = None,
        secret: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {"X-Api-Key": header_secret(secret)} if secret else None
        super().__init__(url, transport=transport, headers=headers)

    def status(self) -> Status:
        with self._reading("OctoPrint"):
            job = self._send("GET", "/api/job").json()
            # 409 means no printer is connected to OctoPrint, so there are no temperatures.
            reply = self._send("GET", "/api/printer", allow=(409,))
            heaters = reply.json().get("temperature", {}) if reply.is_success else {}
            tools = sorted(key for key in heaters if re.fullmatch(r"tool\d+", key))
            labels = {key: f"T{key[4:]}" for key in tools} | {"bed": "bed"}
            return Status(
                state=plain_state(job["state"]),
                filename=job["job"]["file"].get("name"),
                progress=(job["progress"].get("completion") or 0) / 100,
                temperatures=tuple(
                    Temperature(label, heaters[key]["actual"], heaters[key].get("target") or 0)
                    for key, label in labels.items()
                    if key in heaters and heaters[key].get("actual") is not None
                ),
            )

    def upload(self, path: Path, *, overwrite: bool = False) -> str:
        name = safe_name(path.name)
        with self._reading("OctoPrint"):
            # OctoPrint replaces files silently, so look before sending.
            if not overwrite and name.casefold() in self._filenames():
                raise FileOnPrinter(f"{name} is already on the printer (use --overwrite)")
            with path.open("rb") as file:
                # Neither "select" nor "print" is sent; both default to false.
                reply = self._send(
                    "POST",
                    "/api/files/local",
                    files={"file": (name, file)},
                    timeout=600,
                    allow=(409,),
                )
            if reply.status_code == 409:
                raise PrinterError(f"the printer cannot replace {name} now; is it printing?")
            body = reply.json()
            if body.get("effectivePrint"):
                raise PrintStarted("the printer started printing on upload; check it now")
            return body["files"]["local"]["name"]

    def _filenames(self) -> set[str]:
        entries = self._send("GET", "/api/files/local").json()["files"]
        return {entry["name"].casefold() for entry in entries}
