"""Printer connectors. To add a brand, write a module and register it here."""

from printbridge.connectors.base import Connector, PrinterError, Status, Temperature
from printbridge.connectors.moonraker import Moonraker

CONNECTORS: dict[str, type[Moonraker]] = {"moonraker": Moonraker}

__all__ = ["CONNECTORS", "Connector", "PrinterError", "Status", "Temperature"]
