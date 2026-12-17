"""Printer connectors. To add a brand, write a module and register it here."""

from fleetslice.connectors.bambu import Bambu
from fleetslice.connectors.base import (
    IDLE_STATES,
    Connector,
    Filament,
    FileOnPrinter,
    NotSent,
    PrinterError,
    PrintStarted,
    Status,
    Temperature,
    Unconfirmed,
)
from fleetslice.connectors.moonraker import Moonraker
from fleetslice.connectors.octoprint import OctoPrint
from fleetslice.connectors.prusalink import PrusaLink

CONNECTORS: dict[str, type[Moonraker | OctoPrint | PrusaLink | Bambu]] = {
    "moonraker": Moonraker,
    "octoprint": OctoPrint,
    "prusalink": PrusaLink,
    "bambu": Bambu,
}

__all__ = [
    "CONNECTORS",
    "Connector",
    "Filament",
    "FileOnPrinter",
    "IDLE_STATES",
    "NotSent",
    "PrintStarted",
    "PrinterError",
    "Status",
    "Temperature",
    "Unconfirmed",
]
