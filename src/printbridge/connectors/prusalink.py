"""Prusa printers running PrusaLink (API v1), using HTTP Digest login."""

from collections.abc import Iterator
from pathlib import Path
from typing import IO
from urllib.parse import quote

import httpx

from printbridge.connectors.base import (
    FileOnPrinter,
    NotSent,
    PrinterError,
    Status,
    Temperature,
    Unconfirmed,
)
from printbridge.connectors.http import HttpConnector

DEFAULT_USER = "maker"
# PrusaLink state -> the names Moonraker uses, so callers see one vocabulary.
STATES = {"idle": "standby", "ready": "standby", "finished": "complete", "stopped": "cancelled"}


class _FileBody:
    """A request body that restarts from the beginning if a login retry resends it."""

    def __init__(self, file: IO[bytes]) -> None:
        self._file = file

    def __iter__(self) -> Iterator[bytes]:
        self._file.seek(0)
        while chunk := self._file.read(65536):
            yield chunk


class PrusaLink(HttpConnector):
    def __init__(
        self,
        url: str,
        *,
        username: str | None = None,
        secret: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        auth = httpx.DigestAuth(username or DEFAULT_USER, secret or "")
        super().__init__(url, transport=transport, auth=auth)

    def status(self) -> Status:
        with self._reading("PrusaLink"):
            body = self._send("GET", "/api/v1/status").json()
            printer = body["printer"]
            state = printer["state"].lower()
            job = body.get("job") or {}
            temperatures = tuple(
                Temperature(label, printer[f"temp_{key}"], printer.get(f"target_{key}", 0))
                for key, label in (("nozzle", "T0"), ("bed", "bed"))
                if f"temp_{key}" in printer
            )
            return Status(
                state=STATES.get(state, state),
                filename=self._job_filename() if job else None,
                progress=job.get("progress", 0) / 100,
                temperatures=temperatures,
                remaining=job.get("time_remaining"),
                job_ref=str(job.get("id", "")),
            )

    def start(self, name: str) -> None:
        try:
            with self._reading("PrusaLink"):
                target = f"/api/v1/files/{self._storage()}/{quote(name, safe='')}"
        except Unconfirmed as error:  # the print request itself was never sent
            raise NotSent(str(error)) from error
        self._send("POST", target, timeout=60)

    def pause(self) -> None:
        self._send("PUT", f"/api/v1/job/{self._job_id()}/pause")

    def resume(self) -> None:
        self._send("PUT", f"/api/v1/job/{self._job_id()}/resume")

    def cancel(self) -> None:
        self._send("DELETE", f"/api/v1/job/{self._job_id()}")

    def _job_id(self) -> int:
        with self._reading("PrusaLink"):
            response = self._send("GET", "/api/v1/job")
            if response.status_code == 204:
                raise PrinterError("there is no job on the printer")
            return int(response.json()["id"])

    def snapshot(self) -> bytes | None:
        # 204 means no picture yet and 404 that there is no camera.
        response = self._send("GET", "/api/v1/cameras/snap", allow=(404,))
        is_image = response.headers.get("Content-Type", "").startswith("image/")
        return response.content if response.status_code == 200 and is_image else None

    def upload(self, path: Path, *, overwrite: bool = False) -> str:
        with self._reading("PrusaLink"):
            # These GET/HEAD requests also complete the Digest login before the file is sent.
            target = f"/api/v1/files/{self._storage()}/{quote(path.name, safe='')}"
            exists = f"{path.name} is already on the printer (use --overwrite)"
            if not overwrite and self._send("HEAD", target, allow=(404,)).status_code != 404:
                raise FileOnPrinter(exists)
            with path.open("rb") as file:
                reply = self._send(
                    "PUT",
                    target,
                    content=_FileBody(file),
                    headers={
                        "Content-Length": str(path.stat().st_size),
                        "Content-Type": "application/octet-stream",
                        "Overwrite": "?1" if overwrite else "?0",
                        "Print-After-Upload": "?0",
                    },
                    timeout=600,
                    allow=(409,),
                )
            if reply.status_code == 409:
                # Also sent when the file is in use, so only blame the name if not overwriting.
                if not overwrite:
                    raise FileOnPrinter(exists)
                raise PrinterError(f"the printer cannot replace {path.name} now (HTTP 409)")
            return path.name

    def _job_filename(self) -> str | None:
        response = self._send("GET", "/api/v1/job")
        if response.status_code == 204:
            return None
        file = response.json().get("file") or {}
        return file.get("display_name") or file.get("name")

    def _storage(self) -> str:
        """The first writable storage, such as "usb" or "local"."""
        for storage in self._send("GET", "/api/v1/storage").json()["storage_list"]:
            if storage["available"] and not storage.get("read_only"):
                return quote(storage["path"].strip("/"))
        raise PrinterError("the printer has no writable storage; is a USB drive inserted?")
