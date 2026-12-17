"""Saved printers, stored in the operating system's usual config folder."""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from platformdirs import user_config_path


@dataclass(frozen=True)
class Printer:
    kind: str
    url: str


def config_file() -> Path:
    override = os.environ.get("PRINTBRIDGE_CONFIG")
    if override:
        return Path(override)
    return user_config_path("printbridge", appauthor=False) / "printers.json"


def load() -> dict[str, Printer]:
    try:
        text = config_file().read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    return {name: Printer(**fields) for name, fields in json.loads(text).items()}


def save(printers: dict[str, Printer]) -> None:
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {name: asdict(printer) for name, printer in printers.items()}
    # Write beside the target, then swap, so a crash cannot leave half a file.
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(path)
