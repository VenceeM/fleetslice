"""A print queue shared by several printers, and the dispatcher that works through it.

Safety rules, which every change here must keep:

* A print is started only if the user turned auto-start on for that printer and has
  marked its bed clear since its last print. Each start attempt uses up the mark.
* The printer is asked again immediately before starting; only an idle one is started.
* A start whose outcome is unknown is never repeated; the job waits for the user.
* A bed mark lapses after BED_MARK_LASTS: some printers cannot show that they printed since.
* What a G-code file declares cannot be overridden, only what it leaves out be filled in.
* Only one dispatcher can run on a queue at a time, across processes.
* Spool weights can only hold a print back or warn about it, never let one start.
"""

import contextlib
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from fleetslice import automation, config, fleet, gcode, inventory, package
from fleetslice.connectors import IDLE_STATES, Filament, NotSent, PrinterError, PrintStarted

ACTIVE_STATES = ("uploading", "staged", "starting", "printing", "attention")
HISTORY_LIMIT = 500
START_GRACE = 90.0  # seconds a started printer may take to show the print
UPLOAD_RETRY = 60.0
BED_MARK_LASTS = 12 * 3600.0  # seconds


def _address(url: str) -> str:
    """The same text for two spellings of one address."""
    try:
        url = str(httpx.URL(url))  # drops a default port
    except httpx.InvalidURL:
        pass
    return url.rstrip("/").casefold()


class QueueError(Exception):
    """A queue request that cannot be carried out."""


class QueueBusy(QueueError):
    """Another process or object holds the lock."""


# Locking

if os.name == "nt":
    import msvcrt

    def _try_lock(handle: int) -> None:
        msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def _try_lock(handle: int) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def file_lock(path: Path, wait: float = 0.0) -> Iterator[None]:
    """An exclusive lock the operating system drops if the process dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                _try_lock(handle)
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    raise QueueBusy(f"{path.name} is held by another dispatcher") from error
                time.sleep(0.02)
        yield
    finally:
        os.close(handle)


# What a G-code file needs


@dataclass(frozen=True)
class Tool:
    index: int  # as in the G-code: T0 is 0
    material: str
    colour: str | None = None
    grams: float | None = None  # as the slicer estimated, if the file says


@dataclass(frozen=True)
class Requirements:
    model: str | None = None
    nozzles: tuple[float, ...] = ()  # one per tool in the file, or one for all
    tools: tuple[Tool, ...] = ()  # only the toolheads that extrude
    seconds: int | None = None  # estimated printing time


@contextlib.contextmanager
def plain_gcode(path: Path) -> Iterator[Path]:
    """The G-code of a file, unpacked from a .gcode.3mf if need be."""
    if not package.is_package(path):
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="fleetslice-read-") as folder:
        inside = Path(folder) / "plate.gcode"
        try:
            package.extract_gcode(path, inside)
        except package.PackageError as error:
            raise QueueError(str(error)) from error
        yield inside


def read_requirements(path: Path) -> Requirements:
    """Read the settings Orca (and PrusaSlicer) write into the start and end of G-code."""
    with path.open("rb") as file:
        head = file.read(65536)
        size = file.seek(0, os.SEEK_END)
        file.seek(max(len(head), size - 1_048_576))
        text = (head + b"\n" + file.read()).decode("utf-8", errors="replace")
    values = {}
    wanted = (
        r"printer_model|nozzle_diameter|filament_type|filament_colour|filament used \[(?:mm|g)\]"
    )
    for match in re.finditer(rf"^; ({wanted}) = (.*)$", text, re.MULTILINE):
        values[match[1]] = match[2].strip()

    def numbers(key: str) -> tuple[float, ...]:
        try:
            found = tuple(float(v) for v in values.get(key, "").split(",") if v.strip())
        except ValueError:
            return ()
        return found if all(math.isfinite(v) and v >= 0 for v in found) else ()

    materials = [m.strip('" ') for m in values.get("filament_type", "").split(";")]
    colours = [c.strip('" ') for c in values.get("filament_colour", "").split(";")]
    weights = numbers("filament used [g]")
    tools = []
    for index, used in enumerate(numbers("filament used [mm]")):
        if used <= 0:
            continue
        if index >= len(materials) or not materials[index]:
            tools = []  # incomplete: better to ask than to guess
            break
        colour = colours[index] if index < len(colours) and colours[index] else None
        grams = weights[index] if index < len(weights) else None
        tools.append(Tool(index, materials[index], colour, grams))
    model = values.get("printer_model", "").strip('"') or None
    nozzles = numbers("nozzle_diameter")
    time_line = re.search(
        r"^; estimated printing time \(normal mode\) = (.*)$|total estimated time: ([^;\n]*)",
        text, re.MULTILINE,
    )
    seconds = gcode.parse_duration(time_line[1] or time_line[2]) if time_line else None
    return Requirements(model, nozzles if all(nozzles) else (), tuple(tools), seconds)


def selected_tools(path: Path) -> set[int]:
    """Toolheads the G-code switches to, whatever its summary says."""
    found = set()
    with path.open("rb") as file:
        for line in file:
            match = re.match(rb"\s*[Tt](\d{1,2})(?![\w.=])", line)
            if match:
                found.add(int(match[1]))
    return found


def _completed(
    name: str,
    path: Path,
    model: str | None,
    nozzle: float | None,
    materials: Mapping[int, str],
) -> Requirements:
    """What the file needs, with its gaps filled in by the user."""
    with plain_gcode(path) as gcode:
        needs = read_requirements(gcode)
        selected = selected_tools(gcode)
    if nozzle is not None and not 0 < nozzle < 10:
        raise QueueError("the nozzle size is in mm, such as 0.4")

    def refuse(what: str, says: object) -> None:
        raise QueueError(f"{name} was sliced for {what} {says}; that cannot be overridden")

    if model and needs.model and model.casefold() != needs.model.casefold():
        refuse("printer model", needs.model)
    if nozzle and any(abs(n - nozzle) > 1e-3 for n in needs.nozzles):
        refuse("nozzle", "/".join(f"{n:g}" for n in needs.nozzles))
    known = {t.index: t for t in needs.tools}
    for index, material in materials.items():
        if index in known and known[index].material.casefold() != material.casefold():
            refuse(f"toolhead {index + 1} material", known[index].material)
        known.setdefault(index, Tool(index, material))
    unknown = sorted(selected - set(known))
    if known and unknown:
        heads = ", ".join(str(index + 1) for index in unknown)
        raise QueueError(f"{name} does not say which material toolhead {heads} needs; give it")
    return Requirements(
        model or needs.model,
        needs.nozzles or ((nozzle,) if nozzle else ()),
        tuple(known[i] for i in sorted(known)),
        needs.seconds,
    )


# Stored state


@dataclass
class Job:
    id: str
    name: str
    copies: int
    priority: int
    model: str
    nozzles: tuple[float, ...]
    tools: tuple[Tool, ...]
    match_colour: bool = False
    added: float = 0.0
    done: int = 0
    held: str | None = None  # why it waits for the user; None means it may be dispatched
    seconds: int | None = None  # estimated time of one copy


@dataclass
class Run:
    """One copy of a job on one printer."""

    id: str
    job_id: str
    job_name: str
    printer: str
    url: str
    remote: str  # file name on the printer
    state: str  # ACTIVE_STATES, or "done", "failed", "cancelled" in history
    message: str = ""
    changed: float = 0.0
    started: float = 0.0  # when it was first seen printing; 0 if never
    seconds: int | None = None  # the job's estimate
    tools: tuple[Tool, ...] = ()  # the job's, kept after the job is gone


@dataclass(frozen=True)
class BedMark:
    url: str
    marker: str  # the printer's last print when the user marked the bed
    at: float = 0.0  # time.time() of the mark

    def fresh(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) - self.at < BED_MARK_LASTS


@dataclass
class State:
    jobs: dict[str, Job] = field(default_factory=dict)
    runs: list[Run] = field(default_factory=list)  # active ones
    history: list[Run] = field(default_factory=list)
    beds: dict[str, BedMark] = field(default_factory=dict)
    warning: str | None = None

    def run(self, run_id: str) -> Run | None:
        return next((r for r in self.runs if r.id == run_id), None)

    def waiting(self, job: Job) -> int:
        """Copies not yet printed nor given to a printer."""
        return job.copies - job.done - sum(r.job_id == job.id for r in self.runs)

    def ordered(self) -> list[Job]:
        return sorted(self.jobs.values(), key=lambda j: (-j.priority, j.added))


def _decode(data: dict) -> State:
    jobs = {}
    for item in data["jobs"]:
        tools = tuple(Tool(**t) for t in item["tools"])
        job = Job(**{**item, "tools": tools, "nozzles": tuple(item["nozzles"])})
        jobs[job.id] = job
    return State(
        jobs,
        [_run(r) for r in data["runs"]],
        [_run(r) for r in data["history"]],
        {name: BedMark(**mark) for name, mark in data["beds"].items()},
        data.get("warning"),
    )


def _run(item: dict) -> Run:
    return Run(**{**item, "tools": tuple(Tool(**t) for t in item.get("tools", ()))})


def _encode(state: State) -> str:
    return json.dumps(
        {
            "version": 1,
            "jobs": [asdict(job) for job in state.jobs.values()],
            "runs": [asdict(run) for run in state.runs],
            "history": [asdict(run) for run in state.history[-HISTORY_LIMIT:]],
            "beds": {name: asdict(mark) for name, mark in state.beds.items()},
            "warning": state.warning,
        },
        indent=1,
    )


class PrintQueue:
    """The queue on disk. Every method reads and writes it under a lock."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or config.config_file().with_name("queue")
        self.path = self.folder / "queue.json"
        self.files = self.folder / "files"

    def file_of(self, job_id: str, name: str = "") -> Path:
        suffix = package.SUFFIX if name.lower().endswith(package.SUFFIX) else ".gcode"
        return self.files / f"{job_id}{suffix}"

    @contextlib.contextmanager
    def edit(self) -> Iterator[State]:
        """Change the state; it is saved only if the block does not raise."""
        with file_lock(self.folder / "state.lock", wait=30):
            state = self._load()
            before = _encode(state)
            known = {run.id for run in state.history}
            yield state
            self.record(state, known)
            after = _encode(state)
            if after != before:
                if self.path.exists():
                    config.write_private(self.path.with_suffix(".bak"), before)
                config.write_private(self.path, after)

    @property
    def inventory(self) -> inventory.Inventory:
        """The spools and print records kept beside this queue."""
        return inventory.Inventory(self.folder.parent)

    def record(self, state: State, known: set[str]) -> None:
        """Note the runs that finished since known. A failure here never stops the queue."""
        try:
            self.inventory.record([run for run in state.history if run.id not in known])
        except (OSError, ValueError, QueueError) as error:
            state.warning = f"print history and spools could not be updated: {error}"

    def read(self) -> State:
        with self.edit() as state:
            return state

    def _load(self) -> State:
        try:
            return _decode(json.loads(self.path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return State()
        except (ValueError, KeyError, TypeError, AttributeError):
            return self._recover()

    def _recover(self) -> State:
        """Set a damaged file aside and fall back to the previous one, trusting nothing."""
        aside = self.path.with_name(f"queue.json.damaged-{uuid.uuid4().hex[:8]}")
        os.replace(self.path, aside)
        try:
            backup = self.path.with_suffix(".bak").read_text(encoding="utf-8")
            state = _decode(json.loads(backup))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            state = State()
        # The backup is older: a bed mark may be used up and a job may already be printed.
        state.beds.clear()
        for job in state.jobs.values():
            job.held = "recovered from a backup; check what was printed, then retry"
        for run in state.runs:
            run.state = "attention"
        state.warning = f"the queue file was damaged and is kept as {aside.name}"
        config.write_private(self.path, _encode(state))
        return state

    # Jobs

    def add(
        self,
        source: Path,
        *,
        copies: int = 1,
        priority: int = 0,
        model: str | None = None,
        nozzle: float | None = None,
        materials: Mapping[int, str] | None = None,
        match_colour: bool = False,
    ) -> Job:
        """Queue a private copy of a G-code file.

        model, nozzle and materials (toolhead index from 0) say what the file leaves out.
        Raise QueueError if any of them is neither given nor readable, or contradicts it.
        """
        if copies < 1:
            raise QueueError("copies must be at least 1")
        if not source.name.lower().endswith(automation.PRINTABLE_SUFFIXES):
            raise QueueError(f"{source.name} is not a G-code file")
        job_id = uuid.uuid4().hex[:8]
        self.files.mkdir(parents=True, exist_ok=True)
        stored = self.file_of(job_id, source.name)
        try:
            shutil.copyfile(source, stored)
            needs = _completed(source.name, stored, model, nozzle, materials or {})
            model, nozzles = needs.model, needs.nozzles
            found = {"model": model, "nozzle": nozzles, "material": needs.tools}
            missing = [label for label, value in found.items() if not value]
            if missing:
                raise QueueError(
                    f"{source.name} does not say which {', '.join(missing)} it needs; give it"
                )
            job = Job(
                job_id, source.name, copies, priority, model, nozzles, needs.tools,
                match_colour, time.time(), seconds=needs.seconds,
            )
            with self.edit() as state:
                state.jobs[job_id] = job
        except BaseException:
            stored.unlink(missing_ok=True)
            raise
        return job

    def remove(self, job_id: str) -> None:
        with self.edit() as state:
            job = self._job(state, job_id)
            runs = [r for r in state.runs if r.job_id == job_id]
            if any(r.state in ("uploading", "starting", "printing") for r in runs):
                raise QueueError(f"{job.name} is being sent or printed; cancel that first")
            for run in runs:
                finish(state, run, "cancelled", "job removed")
            state.jobs.pop(job_id, None)
        self.file_of(job_id, job.name).unlink(missing_ok=True)

    def retry(self, job_id: str) -> None:
        """Let a held job be dispatched again."""
        with self.edit() as state:
            job = self._job(state, job_id)
            if any(r.job_id == job_id and r.state == "attention" for r in state.runs):
                raise QueueError("first say what happened: queue resolve RUN done|failed|retry")
            job.held = None

    def resolve(self, run_id: str, outcome: str) -> None:
        """The user's verdict on a staged run or one needing attention."""
        with self.edit() as state:
            run = state.run(run_id)
            if run is None or run.state not in ("staged", "attention"):
                raise QueueError(f"no run {run_id} waiting for you")
            job = state.jobs.get(run.job_id)
            match outcome:
                case "done":
                    _release(state, run)
                    finish(state, run, "done", "marked done by the user")
                case "failed":
                    finish(state, run, "failed", "marked failed by the user")
                case "retry":
                    finish(state, run, "cancelled", "sent back to the queue")
                    if job:
                        job.held = None
                case _:
                    raise QueueError("say done, failed or retry")

    @staticmethod
    def _job(state: State, job_id: str) -> Job:
        if job_id not in state.jobs:
            raise QueueError(f"no job {job_id}")
        return state.jobs[job_id]

    # Beds

    def mark_bed_clear(
        self,
        name: str,
        connect: fleet.Connect = automation.create_connector,
    ) -> None:
        """Record that the user says the bed is empty. The printer must be idle now."""
        printer = config.load().get(name)
        if printer is None:
            raise QueueError(f"no printer called {name}")
        connector = connect(printer)
        status = connector.status()
        if status.state not in IDLE_STATES:
            raise QueueError(f"{name} is {status.state}, not idle")
        mark = BedMark(printer.url, connector.print_marker(status), time.time())
        with self.edit() as state:
            state.beds[name] = mark

    def unmark_bed(self, name: str) -> None:
        with self.edit() as state:
            state.beds.pop(name, None)


def _release(state: State, run: Run) -> None:
    """Lift the hold this run put on its job, but not one caused by anything else."""
    job = state.jobs.get(run.job_id)
    if job and job.held and job.held.startswith(f"check {run.printer}:"):
        job.held = None


def finish(state: State, run: Run, outcome: str, message: str) -> None:
    """Move a run to history and update its job. A failure holds the job."""
    state.runs.remove(run)
    run.state, run.message, run.changed = outcome, message, time.time()
    state.history.append(run)
    job = state.jobs.get(run.job_id)
    if job is None:
        return
    if outcome == "done":
        job.done += 1
        if job.done >= job.copies:
            del state.jobs[job.id]
    elif outcome == "failed":
        job.held = f"failed on {run.printer}: {message}"


def incompatibility(job: Job, snapshot: fleet.Snapshot) -> str | None:
    """Why this printer must not print the job, or None. Unknown counts as unsuitable."""
    printer = snapshot.printer
    if not printer.model or printer.model.casefold() != job.model.casefold():
        return f"needs a {job.model}"
    packaged = job.name.lower().endswith(package.SUFFIX)
    if packaged != (printer.kind == "bambu"):
        return f"needs a {'Bambu Lab' if packaged else 'G-code'} printer"
    for tool in job.tools:
        head = tool.index
        nozzles = printer.nozzles
        nozzle = nozzles[0] if len(nozzles) == 1 else nozzles[head] if head < len(nozzles) else None
        wanted = job.nozzles[0] if len(job.nozzles) == 1 else (
            job.nozzles[head] if head < len(job.nozzles) else None
        )
        if nozzle is None or wanted is None or abs(nozzle - wanted) > 1e-3:
            return f"toolhead {head + 1} needs a {wanted} mm nozzle"
        held = snapshot.filaments[head] if head < len(snapshot.filaments) else Filament()
        if not held.material or held.material.casefold() != tool.material.casefold():
            return f"toolhead {head + 1} needs {tool.material}"
        if job.match_colour and (held.colour or "").casefold() != (tool.colour or "?").casefold():
            return f"toolhead {head + 1} needs colour {tool.colour}"
    return None


def _remote_name(job: Job, run_id: str) -> str:
    """Unique per attempt, so nothing is overwritten and the print can be recognised."""
    path = Path(job.name)
    suffix = path.suffix.lower()
    stem = path.stem
    if job.name.lower().endswith(package.SUFFIX):
        suffix, stem = package.SUFFIX, job.name[: -len(package.SUFFIX)]
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", stem)[:60] or "print"
    return f"{stem}-{run_id}{suffix}"


class Dispatcher:
    """Give queued jobs to compatible idle printers, and follow them.

    Use as a context manager: entering takes the dispatch lock (QueueBusy if another
    dispatcher holds it). Call tick() repeatedly, or run().
    """

    def __init__(
        self,
        queue: PrintQueue | None = None,
        *,
        connect: fleet.Connect = automation.create_connector,
        on_event: Callable[[str], None] = lambda message: None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.queue = queue or PrintQueue()
        self.connect = connect
        self.on_event = on_event
        self.clock = clock
        self.fleet = fleet.Fleet(connect)
        self._workers: dict[str, tuple[str, threading.Thread]] = {}  # printer -> run id, thread
        self._retry_at: dict[tuple[str, str], float] = {}  # (printer, job) after a failed upload
        self._warned: set[tuple[str, str, str]] = set()  # low spools already reported
        self._lock: contextlib.AbstractContextManager[None] | None = None

    def __enter__(self) -> "Dispatcher":
        lock = file_lock(self.queue.folder / "dispatch.lock")
        lock.__enter__()
        self._lock = lock
        return self

    def __exit__(self, *exception: object) -> None:
        self.wait()
        if self._lock:
            self._lock.__exit__(None, None, None)
            self._lock = None

    def wait(self) -> None:
        """Wait for uploads and starts that are under way."""
        for _, thread in list(self._workers.values()):
            thread.join()

    def run(self, stop: threading.Event | None = None, interval: float = 10.0) -> None:
        stop = stop or threading.Event()
        while not stop.is_set():
            try:
                self.tick()
            except (OSError, ValueError, TypeError, QueueError) as error:
                self.on_event(f"dispatcher: {error}")
            stop.wait(interval)

    def tick(self, timeout: float = 15.0) -> dict[str, fleet.Snapshot]:
        """Look at every printer once, then upload and start what may be."""
        if self._lock is None:
            raise QueueError("enter the dispatcher before using it")
        self._workers = {n: w for n, w in self._workers.items() if w[1].is_alive()}
        busy = {run_id for run_id, _ in self._workers.values()}
        snapshots = self.fleet.poll(timeout)
        tasks: list[tuple[str, str, Callable[[], None]]] = []
        with self.queue.edit() as state:
            known = {run.id for run in state.history}
            for run in list(state.runs):
                if run.id not in busy:
                    self._follow(state, run, snapshots.get(run.printer))
            self.queue.record(state, known)  # so that planning sees what is left
            self._plan(state, snapshots, tasks)
        for name, run_id, task in tasks:
            thread = threading.Thread(target=task, name=f"dispatch-{name}")
            self._workers[name] = (run_id, thread)
            thread.start()
        return snapshots

    # Following what the printers do

    def _follow(self, state: State, run: Run, snapshot: fleet.Snapshot | None) -> None:
        if run.state == "uploading":  # left behind by a dispatcher that died
            state.runs.remove(run)
            return
        if not snapshot or snapshot.printer.url != run.url:
            # The printer was removed or its address changed: it cannot be followed.
            if run.state == "staged":
                finish(state, run, "cancelled", "its printer is no longer saved")
            elif run.state != "attention":
                self._attention(state, run, "its printer is no longer saved")
            return
        if not snapshot.status:
            return  # nothing is concluded from silence
        status = snapshot.status
        ours = status.filename == run.remote
        printing = status.state in ("printing", "paused")
        if ours and printing:
            if run.state != "printing":
                # Also covers a start by hand, and one whose answer was lost.
                self._set(run, "printing", "")
                state.beds.pop(run.printer, None)
                _release(state, run)
        elif ours and status.state == "complete":
            _release(state, run)
            finish(state, run, "done", "printed")
            self.on_event(f"{run.printer}: finished {run.job_name}")
        elif ours and status.state in ("cancelled", "error"):
            finish(state, run, "failed", f"the print ended as {status.state}")
            self.on_event(f"{run.printer}: {run.job_name} {status.state}")
        elif run.state == "starting":  # no worker: the dispatcher died while starting
            self._attention(state, run, "it is unknown whether the print started")
        elif run.state == "printing":
            other = printing and status.filename is not None
            gone = status.state in IDLE_STATES | {"error"}
            if other or (gone and self.clock() - run.changed >= START_GRACE):
                self._attention(state, run, f"lost track of the print; printer is {status.state}")

    def _set(self, run: Run, state: str, message: str) -> None:
        run.state, run.message, run.changed = state, message, self.clock()
        if state == "printing" and not run.started:
            run.started = run.changed

    def _low(self, name: str, job: Job) -> bool:
        """Report a spool too light for the job; True if the job must not go there."""
        try:
            usage = self.queue.inventory.load()
        except (OSError, ValueError, QueueError) as error:
            self.on_event(f"spools could not be read: {error}")
            return False
        for short in usage.shortages(name, job.tools):
            if (name, job.id, short) not in self._warned:
                self._warned.add((name, job.id, short))
                held = "held: " if usage.hold_when_low else ""
                self.on_event(f"{name}: {held}{job.name}: {short}")
        return usage.hold_when_low and bool(usage.shortages(name, job.tools))

    def _attention(self, state: State, run: Run, message: str) -> None:
        self._set(run, "attention", message)
        if job := state.jobs.get(run.job_id):
            job.held = f"check {run.printer}: {message}"
        self.on_event(f"{run.printer}: {run.job_name} needs you: {message}")

    # Deciding what to do

    def _plan(
        self,
        state: State,
        snapshots: Mapping[str, fleet.Snapshot],
        tasks: list[tuple[str, str, Callable[[], None]]],
    ) -> None:
        for name, snapshot in snapshots.items():
            # A printer seen busy no longer has the bed the user looked at.
            if snapshot.status and snapshot.status.state not in IDLE_STATES:
                state.beds.pop(name, None)
        for name, mark in list(state.beds.items()):
            if not mark.fresh(self.clock()):
                del state.beds[name]
                self.on_event(f"{name}: the bed mark is too old; look and mark it again")

        def ready(name: str) -> bool:
            mark = state.beds.get(name)
            printer = snapshots[name].printer
            return printer.auto_start and mark is not None and mark.url == printer.url

        taken: set[str] = set()  # addresses handled, in case one printer is saved twice
        # Printers that can start at once are offered work first.
        for name in sorted(snapshots, key=lambda n: (not ready(n), n)):
            snapshot = snapshots[name]
            url = _address(snapshot.printer.url)
            if not snapshot.status or snapshot.state not in IDLE_STATES or url in taken:
                continue
            if name in self._workers:
                continue
            run = next((r for r in state.runs if _address(r.url) == url), None)
            if run:
                taken.add(url)
                job = state.jobs.get(run.job_id)
                if run.printer != name or run.state != "staged" or not job or job.held:
                    continue
                if reason := incompatibility(job, snapshot):
                    finish(state, run, "cancelled", f"taken back: {reason}")
                elif ready(name) and not self._low(name, job):
                    tasks.append((name, run.id, self._starter(name, run.id)))
                continue
            for job in state.ordered():
                if job.held or state.waiting(job) < 1 or incompatibility(job, snapshot):
                    continue
                if self.clock() < self._retry_at.get((name, job.id), 0):
                    continue
                if self._low(name, job):
                    continue
                run_id = uuid.uuid4().hex[:8]
                run = Run(
                    run_id, job.id, job.name, name, snapshot.printer.url,
                    _remote_name(job, run_id), "uploading", changed=self.clock(),
                    seconds=job.seconds, tools=job.tools,
                )
                state.runs.append(run)
                taken.add(url)
                tasks.append((name, run_id, self._uploader(name, run_id)))
                break

    # Work done outside the lock

    def _uploader(self, name: str, run_id: str) -> Callable[[], None]:
        def upload() -> None:
            run = self.queue.read().run(run_id)
            printer = config.load().get(name)
            if not run or not printer or printer.url != run.url:
                return
            sent: str | None = None
            started = False
            problem = ""
            try:
                with tempfile.TemporaryDirectory(prefix="fleetslice-queue-") as folder:
                    copy = Path(folder) / run.remote
                    shutil.copyfile(self.queue.file_of(run.job_id, run.job_name), copy)
                    sent = self.connect(printer).upload(copy, overwrite=False)
            except PrintStarted as error:
                started, problem = True, str(error)
            except Exception as error:
                problem = str(error) or type(error).__name__
            with self.queue.edit() as state:
                run = state.run(run_id)
                if run is None:
                    return
                if started:
                    state.beds.pop(name, None)
                    self._attention(state, run, problem)
                elif sent is None:
                    state.runs.remove(run)
                    self._retry_at[(name, run.job_id)] = self.clock() + UPLOAD_RETRY
                    self.on_event(f"{name}: upload of {run.job_name} failed: {problem}")
                else:
                    run.remote = sent
                    self._set(run, "staged", "on the printer, not started")
                    self.on_event(f"{name}: staged {run.job_name}")

        return upload

    def _starter(self, name: str, run_id: str) -> Callable[[], None]:
        def start() -> None:
            try:
                self._start(name, run_id)
            except Exception as error:
                # _start handles failures of the start itself; this is from the checks.
                self.on_event(f"{name}: not started: {error}")

        return start

    def _start(self, name: str, run_id: str) -> None:
        printer = config.load().get(name)
        if not printer or not printer.auto_start:
            return
        # Ask the printer again, right now.
        connector = self.connect(printer)
        status = connector.status()
        if status.state not in IDLE_STATES:
            return
        filaments = fleet.loaded_filaments(printer.filaments, connector.filaments())
        snapshot = fleet.Snapshot(name, printer, status, filaments=filaments)
        marker = connector.print_marker(status)
        with self.queue.edit() as state:
            run = state.run(run_id)
            job = state.jobs.get(run.job_id) if run else None
            mark = state.beds.get(name)
            latest = config.load().get(name)  # auto-start may just have been turned off
            if not run or run.state != "staged" or not job or job.held or latest != printer:
                return
            if run.url != printer.url or incompatibility(job, snapshot) or not mark:
                return
            if self._low(name, job):
                return
            here = _address(printer.url)
            if any(r is not run and r.state != "staged" and _address(r.url) == here
                   for r in state.runs):
                return  # something else is unsettled on this printer, under another name
            if not mark.fresh(self.clock()):
                del state.beds[name]
                return
            if (mark.url, mark.marker) != (printer.url, marker):
                del state.beds[name]
                self.on_event(f"{name}: it has printed since the bed was marked; mark it again")
                return
            # Use up the mark and record the attempt before anything is sent. A mark made
            # under another name for this printer is about the same bed.
            for other, held in list(state.beds.items()):
                if other == name or _address(held.url) == here:
                    del state.beds[other]
            self._set(run, "starting", "")
            remote = run.remote
        try:
            connector.start(remote)
            failure = None
        except Exception as error:
            failure = error
        with self.queue.edit() as state:
            run = state.run(run_id)
            if run is None:
                return
            if failure is None:
                self._set(run, "printing", "")
                self.on_event(f"{name}: started {run.job_name}")
            elif isinstance(failure, NotSent):
                self._set(run, "staged", f"not started: {failure}")
                self.on_event(f"{name}: not reached; mark the bed clear to try again")
            elif isinstance(failure, PrinterError):
                self._attention(state, run, f"start failed or unconfirmed: {failure}")
            else:
                self._attention(state, run, f"start unconfirmed: {type(failure).__name__}")
