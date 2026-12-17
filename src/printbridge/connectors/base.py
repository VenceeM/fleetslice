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


class Connector(Protocol):
    def status(self) -> Status: ...

    def upload(self, path: Path, *, overwrite: bool = False) -> str:
        """Store a file on the printer without starting it. Return its remote name."""
        ...
