"""Printer connectors. To add a brand, write a module and register it here."""

from printbridge.connectors.base import (
    Connector,
    FileOnPrinter,
    PrinterError,
    PrintStarted,
    Status,
    Temperature,
)
from printbridge.connectors.moonraker import Moonraker
from printbridge.connectors.octoprint import OctoPrint
from printbridge.connectors.prusalink import PrusaLink

CONNECTORS: dict[str, type[Moonraker] | type[OctoPrint] | type[PrusaLink]] = {
    "moonraker": Moonraker,
    "octoprint": OctoPrint,
    "prusalink": PrusaLink,
}

__all__ = [
    "CONNECTORS",
    "Connector",
    "FileOnPrinter",
    "PrintStarted",
    "PrinterError",
    "Status",
    "Temperature",
]
