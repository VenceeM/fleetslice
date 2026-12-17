"""Klipper printers running Moonraker, including the Snapmaker U1."""

from pathlib import Path
from typing import Any

import httpx

from printbridge.connectors.base import (
    IDLE_STATES,
    Filament,
    FileOnPrinter,
    PrinterError,
    PrintStarted,
    Status,
    Temperature,
)
from printbridge.connectors.http import HttpConnector

# Klipper object name -> label. The U1 has four toolheads; other printers have fewer.
HEATERS = {
    "extruder": "T0",
    "extruder1": "T1",
    "extruder2": "T2",
    "extruder3": "T3",
    "heater_bed": "bed",
}


def _state(objects: dict[str, Any]) -> str:
    """print_stats, corrected for a printer that is not ready or is busy with other G-code."""
    state = objects.get("print_stats", {}).get("state", "unknown")
    klipper = objects.get("webhooks", {}).get("state", "ready")
    if klipper != "ready":
        return "error" if klipper in ("shutdown", "error") else "unknown"
    if state in IDLE_STATES:
        if objects.get("pause_resume", {}).get("is_paused"):
            return "paused"
        if objects.get("idle_timeout", {}).get("state") == "Printing":
            return "busy"
    return state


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
        names = ["print_stats", "virtual_sdcard", "webhooks", "idle_timeout", "pause_resume"]
        query = "&".join([*names, *HEATERS])
        with self._reading("Moonraker"):
            objects = self._result("GET", f"/printer/objects/query?{query}")["status"]
            job = objects.get("print_stats", {})
            state = _state(objects)
            filename = job.get("filename") or None
            progress = objects.get("virtual_sdcard", {}).get("progress", 0.0)
            remaining = None
            if filename and state in ("printing", "paused"):
                remaining = self._remaining(filename, job.get("print_duration"), progress)
            return Status(
                state=state,
                filename=filename,
                progress=progress,
                temperatures=tuple(
                    Temperature(label, objects[key]["temperature"], objects[key]["target"])
                    for key, label in HEATERS.items()
                    if key in objects
                ),
                remaining=remaining,
                job_ref=str(job.get("total_duration", "")),
            )

    def _remaining(self, filename: str, printed: float | None, progress: float) -> float | None:
        """The slicer's estimate minus time printed, else a guess from the progress."""
        if printed is None:
            return None
        try:
            reply = self._result("GET", "/server/files/metadata", params={"filename": filename})
            estimate = reply.get("estimated_time")
        except (PrinterError, ValueError, AttributeError):
            estimate = None
        if estimate:
            return max(0.0, estimate - printed)
        return printed * (1 - progress) / progress if progress > 0 else None

    def start(self, name: str) -> None:
        self._send("POST", "/printer/print/start", params={"filename": name}, timeout=60)

    def pause(self) -> None:
        self._send("POST", "/printer/print/pause", timeout=60)

    def resume(self) -> None:
        self._send("POST", "/printer/print/resume", timeout=60)

    def cancel(self) -> None:
        self._send("POST", "/printer/print/cancel", timeout=60)

    def print_marker(self, status: Status) -> str:
        """Adds the newest job in Moonraker's history, which is an optional component."""
        marker = super().print_marker(status)
        with self._reading("Moonraker"):
            reply = self._send("GET", "/server/history/list?limit=1&order=desc", allow=(404,))
            if reply.status_code == 404:
                return marker
            jobs = reply.json().get("result", {}).get("jobs", [])
            return f"{marker}|{jobs[0]['job_id']}" if jobs else marker

    def filaments(self) -> tuple[Filament | None, ...] | None:
        """The Snapmaker U1's print_task_config object; other Klipper printers lack it."""
        with self._reading("Moonraker"):
            reply = self._result("GET", "/printer/objects/query?print_task_config")
            config = reply.get("status", {}).get("print_task_config")
            if not config or "filament_type" not in config:
                return None
            mapping = config.get("extruder_map_table", [])
            found: list[Filament | None] = []
            for head, material in enumerate(config["filament_type"]):
                if head < len(mapping) and mapping[head] != head:
                    # G-code tool numbers are redirected to another head: do not guess.
                    found.append(Filament())
                elif not config["filament_exist"][head]:
                    found.append(Filament())
                elif material in ("", "NONE"):
                    found.append(None)
                else:
                    kind = config.get("filament_sub_type", [])
                    if head < len(kind) and kind[head] in ("CF", "GF"):
                        material = f"{material}-{kind[head]}"
                    rgba = config.get("filament_color_rgba", [])
                    colour = f"#{rgba[head][:6].upper()}" if head < len(rgba) else None
                    found.append(Filament(material, colour))
            return tuple(found)

    def snapshot(self) -> bytes | None:
        with self._reading("Moonraker"):
            for camera in self._result("GET", "/server/webcams/list")["webcams"]:
                address = camera.get("snapshot_url")
                if camera.get("enabled", True) and address:
                    if "://" not in address:
                        # Relative paths belong to the web server, not Moonraker's own port.
                        base = httpx.URL(self.url)
                        root = base.copy_with(port=None, path="/")
                        address = str(root.join(address))
                    if picture := self._image(address):
                        return picture
        return None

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
