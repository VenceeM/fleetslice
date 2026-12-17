"""Look after several printers at once. Nothing here starts a print."""

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from printbridge import automation, config
from printbridge.connectors import Connector, Filament, Status

Connect = Callable[[config.Printer], Connector]


def loaded_filaments(
    entered: Sequence[Filament | None], reported: Sequence[Filament | None] | None
) -> tuple[Filament, ...]:
    """What each toolhead holds: the printer's report, else what the user entered."""
    reported = reported or ()
    merged = []
    for head in range(max(len(entered), len(reported))):
        said = reported[head] if head < len(reported) else None
        typed = entered[head] if head < len(entered) else None
        merged.append(said or typed or Filament())
    return tuple(merged)


@dataclass(frozen=True)
class Snapshot:
    """One printer as last seen. status is None if it could not be asked."""

    name: str
    printer: config.Printer
    status: Status | None = None
    error: str | None = None
    filaments: tuple[Filament, ...] = ()
    checked: float = 0.0  # time.time() of the answer

    @property
    def state(self) -> str:
        return self.status.state if self.status else "unreachable"


def probe(name: str, printer: config.Printer, connect: Connect) -> Snapshot:
    """Ask one printer. Never raises; a failure is reported in the snapshot."""
    try:
        connector = connect(printer)
        status = connector.status()
        filaments = loaded_filaments(printer.filaments, connector.filaments())
    except Exception as error:  # one broken printer must not break the fleet
        message = str(error) or type(error).__name__
        if printer.secret:
            message = message.replace(printer.secret, "•••")
        return Snapshot(name, printer, error=message, checked=time.time())
    return Snapshot(name, printer, status, filaments=filaments, checked=time.time())


class Fleet:
    """Poll saved printers concurrently.

    A printer that has not answered within the timeout is reported as unreachable and
    is not asked again until that request ends, so it never holds up the others.
    poll() blocks for up to the timeout; call it from a worker thread in a GUI.
    """

    def __init__(
        self,
        connect: Connect = automation.create_connector,
        load: Callable[[], Mapping[str, config.Printer]] = config.load,
    ) -> None:
        self.connect = connect
        self.load = load
        self._running: dict[str, tuple[config.Printer, threading.Thread, list[Snapshot]]] = {}

    def poll(self, timeout: float = 15.0) -> dict[str, Snapshot]:
        printers = self.load()
        for name, printer in printers.items():
            if name not in self._running:
                self._running[name] = self._ask(name, printer)
        deadline = time.monotonic() + timeout
        snapshots = {}
        for name, printer in printers.items():
            asked, thread, result = self._running[name]
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                snapshots[name] = Snapshot(name, printer, error="no answer yet")
                continue
            del self._running[name]
            # An answer about settings that have since changed is of no use.
            if asked == printer and result:
                snapshots[name] = result[0]
            else:
                snapshots[name] = Snapshot(name, printer, error="settings changed; ask again")
        return snapshots

    def _ask(
        self, name: str, printer: config.Printer
    ) -> tuple[config.Printer, threading.Thread, list[Snapshot]]:
        result: list[Snapshot] = []
        thread = threading.Thread(
            target=lambda: result.append(probe(name, printer, self.connect)), daemon=True
        )
        thread.start()
        return printer, thread, result
