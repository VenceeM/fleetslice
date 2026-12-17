"""Klipper printers running Moonraker, including the Snapmaker U1."""

from pathlib import Path
from typing import Any

import httpx

from printbridge.connectors.base import FileOnPrinter, PrintStarted, Status, Temperature
from printbridge.connectors.http import HttpConnector

# Klipper object name -> label. The U1 has four toolheads; other printers have fewer.
HEATERS = {
    "extruder": "T0",
    "extruder1": "T1",
    "extruder2": "T2",
    "extruder3": "T3",
    "heater_bed": "bed",
}


class Moonraker(HttpConnector):
    def __init__(
        self,
        url: str,
        *,
        username: str | None = None,
        secret: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(url, transport=transport)

    def status(self) -> Status:
        # Moonraker leaves out objects the printer does not have.
        query = "&".join(["print_stats", "virtual_sdcard", *HEATERS])
        with self._reading("Moonraker"):
            objects = self._result("GET", f"/printer/objects/query?{query}")["status"]
            job = objects.get("print_stats", {})
            return Status(
                state=job.get("state", "unknown"),
                filename=job.get("filename") or None,
                progress=objects.get("virtual_sdcard", {}).get("progress", 0.0),
                temperatures=tuple(
                    Temperature(label, objects[key]["temperature"], objects[key]["target"])
                    for key, label in HEATERS.items()
                    if key in objects
                ),
            )

    def upload(self, path: Path, *, overwrite: bool = False) -> str:
        with self._reading("Moonraker"):
            if not overwrite and path.name in self._filenames():
                raise FileOnPrinter(f"{path.name} is already on the printer (use --overwrite)")
            with path.open("rb") as file:
                # No "print" field is sent, so Moonraker stores the file and does not start it.
                reply = self._result(
                    "POST",
                    "/server/files/upload",
                    data={"root": "gcodes"},
                    files={"file": (path.name, file)},
                    timeout=600,
                )
            if reply.get("print_started"):
                raise PrintStarted("the printer started printing on upload; check it now")
            return reply["item"]["path"]

    def _filenames(self) -> set[str]:
        return {entry["path"] for entry in self._result("GET", "/server/files/list?root=gcodes")}

    def _result(self, method: str, path: str, **kwargs: Any) -> Any:
        body = self._send(method, path, **kwargs).json()
        # File uploads reply without the usual "result" wrapper.
        return body.get("result", body)
