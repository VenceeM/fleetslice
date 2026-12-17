"""What every printer family must provide."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class PrinterError(Exception):
    """A printer could not be reached or refused a request."""


class FileOnPrinter(PrinterError):
    """The upload was refused because a file of that name is already there."""


class PrintStarted(PrinterError):
    """The printer reports that an upload started a print."""


class NotSent(PrinterError):
    """The printer was not reached, so it cannot have acted on the request."""


class Unconfirmed(PrinterError):
    """The request may or may not have been carried out."""


# States in which a printer can be given a new print. Anything else is left alone.
IDLE_STATES = frozenset({"standby", "complete", "cancelled"})


@dataclass(frozen=True)
class Filament:
    """What one toolhead holds. Both None means empty or not usable."""

    material: str | None = None  # "PLA", "PETG", ...
    colour: str | None = None  # "#RRGGBB"


@dataclass(frozen=True)
class Temperature:
    name: str
    actual: float
    target: float


@dataclass(frozen=True)
class Status:
    state: str
    filename: str | None
    progress: float  # 0.0 to 1.0
    temperatures: tuple[Temperature, ...]
    remaining: float | None = None  # estimated seconds left
    job_ref: str = ""  # whatever else the printer says about its last print


class Connector(Protocol):
    def status(self) -> Status: ...

    def upload(self, path: Path, *, overwrite: bool = False) -> str:
        """Store a file on the printer without starting it. Return its remote name."""
        ...

    def start(self, name: str) -> None:
        """Print a stored file. Raise Unconfirmed if it is unknown whether it started."""
        ...

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    def cancel(self) -> None: ...

    def print_marker(self, status: Status) -> str:
        """Text that changes whenever the printer runs another print."""
        ...

    def filaments(self) -> tuple[Filament | None, ...] | None:
        """Loaded filament per toolhead if the printer reports it, else None.

        A None entry means the printer does not say what that toolhead holds.
        """
        ...

    def snapshot(self) -> bytes | None:
        """A camera picture, or None if there is no camera that can be asked safely."""
        ...
