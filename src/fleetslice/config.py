"""Saved printers, stored in the operating system's usual config folder."""

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from platformdirs import user_config_path

from fleetslice.connectors.base import Filament


@dataclass(frozen=True)
class Printer:
    kind: str
    url: str
    username: str | None = None
    secret: str | None = field(default=None, repr=False)  # API key or password
    model: str | None = None  # as the slicer names it, e.g. "Snapmaker U1"
    nozzles: tuple[float, ...] = ()  # mm; one for every toolhead, or one each
    filaments: tuple[Filament | None, ...] = ()  # entered by the user, per toolhead
    auto_start: bool = False  # whether the dispatcher may start prints here
    serial: str | None = None  # Bambu Lab only: the serial number
    fingerprint: str | None = None  # Bambu Lab only: SHA-256 of its certificate


def config_file() -> Path:
    override = os.environ.get("FLEETSLICE_CONFIG")
    if override:
        return Path(override)
    return user_config_path("fleetslice", appauthor=False) / "printers.json"


def write_private(path: Path, text: str) -> None:
    """Replace a file so that only its owner can read it.

    Windows ignores these permission bits; there the per-user AppData folder protects the file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write beside the target, then swap, so a crash cannot leave half a file.
    # mkstemp creates the file with mode 0600, so a secret is never readable by others.
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def load() -> dict[str, Printer]:
    try:
        text = config_file().read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    return {name: _printer(fields) for name, fields in json.loads(text).items()}


def _printer(fields: dict) -> Printer:
    fields = dict(fields)
    fields["nozzles"] = tuple(map(float, fields.get("nozzles", ())))
    fields["filaments"] = tuple(
        None if item is None else Filament(**item) for item in fields.get("filaments", ())
    )
    fields["auto_start"] = fields.get("auto_start", False) is True
    return Printer(**fields)


def save(printers: dict[str, Printer]) -> None:
    data = {
        # Unset settings are left out.
        name: {k: v for k, v in asdict(printer).items() if v not in (None, False, (), [])}
        for name, printer in printers.items()
    }
    write_private(config_file(), json.dumps(data, indent=2))


def update(name: str, **changes: object) -> Printer:
    """Change settings of a saved printer."""
    printers = load()
    if name not in printers:
        raise KeyError(f"no printer called {name}")
    printers[name] = replace(printers[name], **changes)
    save(printers)
    return printers[name]
