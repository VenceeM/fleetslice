"""Printer setup, folder watching and batch slicing, shared by the command line and GUI.

Nothing here ever starts a print; only print_queue.Dispatcher does, under its safety rules.
"""

import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from fleetslice import config, engine, package
from fleetslice.connectors import (
    CONNECTORS,
    Connector,
    FileOnPrinter,
    PrinterError,
    PrintStarted,
    bambu_net,
)

# Printers


def candidate_urls(address: str, kind: str = "moonraker") -> list[str]:
    """Expand a bare host into the places that kind of server usually listens."""
    url = address if "://" in address else f"http://{address}"
    url = url.rstrip("/")
    parts = urlsplit(url)
    if "@" in parts.netloc:
        # It would be shown by "list" and in error messages.
        raise PrinterError("do not put a user name or password in the address")
    has_port = ":" in parts.netloc.rsplit("]", 1)[-1]
    if kind == "bambu":
        # The ports are fixed, and nothing here is spoken over HTTP.
        if has_port or parts.scheme not in ("http", "bambu"):
            raise PrinterError("give only the IP address or host name of a Bambu Lab printer")
        return [f"bambu://{parts.netloc}"]
    if has_port:
        return [url]
    match kind:
        case "moonraker":
            return [f"{url}:7125", url]
        case "octoprint":
            return [url, f"{url}:5000"]
        case _:
            return [url]


def create_connector(printer: config.Printer) -> Connector:
    kind = CONNECTORS.get(printer.kind)
    if kind is None:
        raise PrinterError(f"unknown kind of printer: {printer.kind}")
    extra = {}
    if printer.kind == "bambu":
        extra = {
            "serial": printer.serial,
            "fingerprint": printer.fingerprint,
            "model": printer.model,
        }
    return kind(printer.url, username=printer.username, secret=printer.secret, **extra)


def identified(printer: config.Printer) -> config.Printer:
    """Remember a Bambu Lab printer's certificate the first time, before any login."""
    if printer.kind != "bambu" or printer.fingerprint:
        return printer
    if not printer.serial:
        raise PrinterError("give the printer's serial number")
    host = urlsplit(printer.url).hostname or ""
    fingerprint = bambu_net.read_fingerprint(host, CONNECTORS["bambu"].mqtt_port, printer.serial)
    return replace(printer, fingerprint=fingerprint)


def connect(name: str) -> Connector:
    printer = config.load().get(name)
    if printer is None:
        raise PrinterError(f"no printer called {name}; see 'fleetslice list'")
    return create_connector(printer)


def add_printer(
    name: str,
    address: str,
    kind: str = "moonraker",
    *,
    username: str | None = None,
    secret: str | None = None,
    serial: str | None = None,
    model: str | None = None,
) -> config.Printer:
    """Save a printer once it answers. Raise PrinterError if no address works."""
    failures = []
    for url in candidate_urls(address, kind):
        printer = config.Printer(kind, url, username, secret, serial=serial, model=model)
        try:
            printer = identified(printer)
            create_connector(printer).status()
        except PrinterError as error:
            failures.append(str(error))
            continue
        config.save(config.load() | {name: printer})
        return printer
    raise PrinterError("\n".join(failures))


# Folder watching

GCODE_SUFFIXES = (".gcode", ".gco", ".g", ".bgcode")
# What can be queued: G-code, or the package Bambu Lab printers take.
PRINTABLE_SUFFIXES = (*GCODE_SUFFIXES, ".gcode.3mf")


@dataclass(frozen=True)
class WatchEvent:
    kind: str  # "uploaded", "skipped", "failed" or "print-started"
    path: Path
    message: str


def state_file() -> Path:
    return config.config_file().with_name("watch-state.json")


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class Watcher:
    """Upload G-code that appears or changes in a folder (subfolders are ignored).

    Call poll() repeatedly. A file is sent once its size and time have stayed the
    same for `settle` seconds. What was sent is remembered between runs, by content.
    Files already there when watching begins are left alone unless include_existing.
    Files on the printer are never overwritten.
    """

    def __init__(
        self,
        folder: Path,
        printer: str,
        connector: Connector,
        *,
        settle: float = 5.0,
        retry: float = 30.0,
        include_existing: bool = False,
        state: Path | None = None,
    ) -> None:
        if not folder.is_dir():
            raise NotADirectoryError(f"{folder} is not a folder")
        self.folder = folder.resolve()
        self.printer = printer
        self.connector = connector
        self.suffixes = getattr(connector, "suffixes", GCODE_SUFFIXES)
        self.settle = settle
        self.retry = retry
        self.state = state or state_file()
        self._pending: dict[Path, tuple[tuple[int, int], float]] = {}  # signature, since
        self._done: dict[Path, tuple[int, int]] = {}
        self._retry_at: dict[Path, float] = {}
        if not include_existing:
            self._done = {p: s for p in self._files() if (s := self._signature(p))}
        self._read_state()  # fail early if the file is damaged

    def poll(self, now: float | None = None) -> list[WatchEvent]:
        now = time.monotonic() if now is None else now
        events = []
        for path in self._files():
            signature = self._signature(path)
            if signature is None or signature[0] == 0 or self._done.get(path) == signature:
                continue
            seen = self._pending.get(path)
            if seen is None or seen[0] != signature:
                seen = self._pending[path] = (signature, now)
                self._retry_at.pop(path, None)
            if now - seen[1] >= self.settle and now >= self._retry_at.get(path, now):
                if event := self._send(path, signature, now):
                    events.append(event)
        return events

    def _files(self) -> list[Path]:
        return sorted(
            path
            for path in self.folder.iterdir()
            if path.name.lower().endswith(self.suffixes)
            and not path.name.startswith(".")
            and path.is_file()
        )

    @staticmethod
    def _signature(path: Path) -> tuple[int, int] | None:
        try:
            info = path.stat()
        except OSError:
            return None  # moved or deleted since it was listed
        return info.st_size, info.st_mtime_ns

    def _send(self, path: Path, signature: tuple[int, int], now: float) -> WatchEvent | None:
        try:
            digest = _digest(path)
            if self._read_state().get(self.printer, {}).get(path.name) == digest:
                self._done[path] = signature
                return None
            remote = self.connector.upload(path, overwrite=False)
        except FileOnPrinter:
            self._done[path] = signature
            message = f"not sent: the printer already has a file called {path.name}"
            return WatchEvent("skipped", path, message)
        except PrintStarted as error:
            self._done[path] = signature
            self._remember(path.name, digest)
            return WatchEvent("print-started", path, str(error))
        except (PrinterError, OSError) as error:
            self._retry_at[path] = now + self.retry
            return WatchEvent("failed", path, str(error))
        if self._signature(path) != signature:
            message = f"{path.name} changed while uploading; check the copy on the printer"
            return WatchEvent("failed", path, message)
        self._done[path] = signature
        self._remember(path.name, digest)
        return WatchEvent("uploaded", path, f"uploaded {remote}")

    def _read_state(self) -> dict[str, dict[str, str]]:
        try:
            return json.loads(self.state.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError as error:
            raise OSError(f"{self.state} is damaged; delete it to start over") from error

    def _remember(self, name: str, digest: str) -> None:
        sent = self._read_state()
        sent.setdefault(self.printer, {})[name] = digest
        config.write_private(self.state, json.dumps(sent, indent=2))


def watch(
    watcher: Watcher,
    on_event: Callable[[WatchEvent], None],
    *,
    interval: float = 2.0,
    stop: threading.Event | None = None,
) -> None:
    """Poll until stop is set. Stops by itself if a printer reports a print started."""
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            events = watcher.poll()
        except OSError as error:
            events = [WatchEvent("failed", watcher.folder, str(error))]
        for event in events:
            on_event(event)
        if any(event.kind == "print-started" for event in events):
            return
        stop.wait(interval)


# Batch slicing

U1_MACHINE = "Snapmaker U1 (0.4 nozzle)"
U1_PROCESS = "0.20mm Standard"
U1_FILAMENT = "Generic PLA @U1"
COLOURS = ("#e6e6e6", "#e53935", "#1e88e5", "#fdd835")


@dataclass(frozen=True)
class SliceSettings:
    """Profile names may be given in full or as the start of a name."""

    machine: str = U1_MACHINE
    process: str = U1_PROCESS
    filaments: tuple[str, ...] = (U1_FILAMENT,)  # one for all toolheads, or one each
    colours: tuple[str, ...] = COLOURS
    toolhead: int = 1
    plate: str | None = None
    overrides: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SliceResult:
    model: Path
    outputs: tuple[Path, ...] = ()
    error: str | None = None


def find_models(paths: Sequence[Path]) -> list[Path]:
    """Keep files as given and replace each folder with the STL files inside it."""
    models = []
    for path in paths:
        if path.is_dir():
            models += sorted(p for p in path.iterdir() if p.suffix.lower() == ".stl")
        else:
            models.append(path)
    return models


def _profile_name(profiles: engine.Profiles, kind: str, wanted: str, machine: str | None) -> str:
    names = profiles.names(kind, machine)
    if wanted in names:
        return wanted
    for name in names:
        if name.startswith(wanted):
            return name
    available = ", ".join(names) or "none"
    raise engine.EngineError(f"no {kind} profile '{wanted}'; available: {available}")


def _job_template(profiles: engine.Profiles, settings: SliceSettings) -> dict:
    """Everything an engine.Job needs apart from the model."""
    machine = _profile_name(profiles, "machine", settings.machine, None)
    heads = len(profiles.resolve("machine", machine).get("nozzle_diameter", [None]))
    resolved = profiles.resolve("machine", machine)
    filaments, process = settings.filaments, settings.process
    if engine.is_bambu(resolved):
        heads = 1  # one filament: the U1's defaults give way to this printer's own
        if process == U1_PROCESS:
            process = resolved.get("default_print_profile", process)
        if filaments == (U1_FILAMENT,):
            filaments = tuple(resolved.get("default_filament_profile", filaments)[:1])
    if len(filaments) == 1:
        filaments = filaments * heads
    if len(filaments) != heads:
        raise engine.EngineError(f"give one filament, or one for each of {heads} toolheads")
    if not 1 <= settings.toolhead <= heads:
        raise engine.EngineError(f"toolhead must be from 1 to {heads}")
    colours = tuple(settings.colours[i % len(settings.colours)] for i in range(heads))
    return {
        "machine": machine,
        "process": _profile_name(profiles, "process", process, machine),
        "filaments": tuple(
            _profile_name(profiles, "filament", name, machine) for name in filaments
        ),
        "colours": colours,
        "toolhead": settings.toolhead,
        "plate": settings.plate,
        "overrides": dict(settings.overrides),
    }


def _slice_one(
    executable: Path,
    profiles: engine.Profiles,
    job: engine.Job,
    out_dir: Path,
    overwrite: bool,
    timeout: float,
) -> SliceResult:
    model = job.model
    bambu = engine.is_bambu(profiles.resolve("machine", job.machine))
    extension = package.SUFFIX if bambu else ".gcode"
    taken = f"{out_dir / model.stem}{extension} already exists (use overwrite)"
    if not overwrite and (out_dir / f"{model.stem}{extension}").exists():
        return SliceResult(model, error=taken)
    if not model.is_file():
        return SliceResult(model, error="file not found")
    with tempfile.TemporaryDirectory(prefix="fleetslice-") as folder:
        work = Path(folder)
        arguments = engine.slice_arguments(profiles, job, work)
        try:
            run = subprocess.run(
                [str(executable), *arguments],
                cwd=work,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return SliceResult(model, error=f"slicing took longer than {timeout:.0f} s")
        made = sorted(work.glob("*.gcode"))
        if bambu:
            made = [work / engine.PACKAGE] if (work / engine.PACKAGE).is_file() else []
        if run.returncode != 0 or not made:
            detail = (run.stderr + run.stdout).strip()[-400:]
            return SliceResult(model, error=f"slicing failed (exit {run.returncode}): {detail}")
        if bambu:
            try:
                package.extract_gcode(made[0], work / "check.gcode")
            except package.PackageError:
                return SliceResult(model, error="the model needs more than one plate")
        outputs = []
        for number, source in enumerate(made, 1):
            suffix = "" if len(made) == 1 else f"-plate{number}"
            target = out_dir / f"{model.stem}{suffix}{extension}"
            if not overwrite and target.exists():
                return SliceResult(model, tuple(outputs), f"{target} already exists")
            # Copy under another extension first, so a folder watcher never sees half a file.
            partial = target.with_name(target.name + ".part")
            shutil.copyfile(source, partial)
            partial.replace(target)
            outputs.append(target)
    return SliceResult(model, tuple(outputs))


def slice_models(
    models: Sequence[Path],
    out_dir: Path,
    settings: SliceSettings | None = None,
    *,
    overwrite: bool = False,
    orca: str | None = None,
    timeout: float = 1800,
    on_result: Callable[[SliceResult], None] | None = None,
) -> list[SliceResult]:
    """Slice each model into out_dir/<model name>.gcode, or .gcode.3mf for Bambu Lab printers.

    Raise EngineError if the engine or a profile is missing. A model that fails is
    reported in its SliceResult and does not stop the others. This blocks, so a
    GUI should call it from a worker thread.
    """
    settings = settings or SliceSettings()
    engines = engine.load_engines(orca)
    found = next(
        (e for e in engines
         if any(n.startswith(settings.machine) for n in e.profiles.names("machine"))),
        engines[0],
    )
    executable, profiles = found.executable.resolve(), found.profiles
    template = _job_template(profiles, settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for model in models:
        job = engine.Job(model=model.resolve(), **template)
        try:
            result = _slice_one(executable, profiles, job, out_dir.resolve(), overwrite, timeout)
        except (engine.EngineError, OSError) as error:
            result = SliceResult(job.model, error=str(error))
        results.append(result)
        if on_result:
            on_result(result)
    return results
