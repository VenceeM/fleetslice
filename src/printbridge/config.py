"""Saved printers, stored in the operating system's usual config folder."""

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from platformdirs import user_config_path


@dataclass(frozen=True)
class Printer:
    kind: str
    url: str
    username: str | None = None
    secret: str | None = field(default=None, repr=False)  # API key or password


def config_file() -> Path:
    override = os.environ.get("PRINTBRIDGE_CONFIG")
    if override:
        return Path(override)
    return user_config_path("printbridge", appauthor=False) / "printers.json"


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
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def load() -> dict[str, Printer]:
    try:
        text = config_file().read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    return {name: Printer(**fields) for name, fields in json.loads(text).items()}


def save(printers: dict[str, Printer]) -> None:
    data = {
        name: {key: value for key, value in asdict(printer).items() if value is not None}
        for name, printer in printers.items()
    }
    write_private(config_file(), json.dumps(data, indent=2))
