"""Klipper printers running Moonraker, including the Snapmaker U1."""

from pathlib import Path
from typing import Any

import httpx

from printbridge.connectors.base import PrinterError, Status, Temperature

# Klipper object name -> label. The U1 has four toolheads; other printers have fewer.
HEATERS = {
    "extruder": "T0",
    "extruder1": "T1",
    "extruder2": "T2",
    "extruder3": "T3",
    "heater_bed": "bed",
}


class Moonraker:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None) -> None:
        self.url = url
        # trust_env=False: a system HTTP proxy must not intercept LAN traffic.
        self._client = httpx.Client(
            base_url=url, timeout=10, transport=transport, trust_env=False
        )

    def status(self) -> Status:
        # Moonraker leaves out objects the printer does not have.
        query = "&".join(["print_stats", "virtual_sdcard", *HEATERS])
        objects = self._request("GET", f"/printer/objects/query?{query}")["status"]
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
        if not overwrite and path.name in self._filenames():
            raise PrinterError(f"{path.name} is already on the printer (use --overwrite)")
        with path.open("rb") as file:
            # No "print" field is sent, so Moonraker stores the file and does not start it.
            reply = self._request(
                "POST",
                "/server/files/upload",
                data={"root": "gcodes"},
                files={"file": (path.name, file)},
                timeout=600,
            )
        if reply.get("print_started"):
            raise PrinterError("the printer started printing on upload; check it now")
        return reply["item"]["path"]

    def _filenames(self) -> set[str]:
        return {entry["path"] for entry in self._request("GET", "/server/files/list?root=gcodes")}

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
            body = response.json()
            # File uploads reply without the usual "result" wrapper.
            return body.get("result", body)
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            raise PrinterError(f"{self.url} answered HTTP {code}") from error
        except httpx.HTTPError as error:
            raise PrinterError(f"cannot reach {self.url}: {error}") from error
        except ValueError as error:
            raise PrinterError(f"{self.url} is not a Moonraker server") from error
