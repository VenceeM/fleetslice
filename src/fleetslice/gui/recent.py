"""The files opened lately."""

from pathlib import Path

from PySide6.QtCore import QSettings

LIMIT = 8


def load(settings: QSettings) -> list[Path]:
    """Recent files that still exist, newest first."""
    stored = settings.value("recent", [])
    if isinstance(stored, str):  # QSettings gives a list of one back as its item
        stored = [stored]
    return [Path(name) for name in stored or [] if Path(name).is_file()]


def add(settings: QSettings, paths: list[Path]) -> None:
    new = [str(Path(path).resolve()) for path in paths]
    old = [str(path) for path in load(settings)]
    settings.setValue("recent", list(dict.fromkeys(new + old))[:LIMIT])
