"""Read a .gcode.3mf: the zip holding sliced G-code that Bambu Lab printers print."""

import re
import shutil
import zipfile
from pathlib import Path

SUFFIX = ".gcode.3mf"
PLATE = "Metadata/plate_1.gcode"  # the one a start command names
MAX_GCODE = 2_000_000_000  # bytes unpacked


class PackageError(ValueError):
    """Not a .gcode.3mf that can be printed."""


def is_package(path: Path) -> bool:
    return path.name.lower().endswith(SUFFIX)


def extract_gcode(path: Path, target: Path) -> None:
    """Write out the G-code. Exactly one sliced plate, the first, is accepted."""
    try:
        with zipfile.ZipFile(path) as archive:
            sliced = re.compile(r"Metadata/plate_\d+\.gcode")
            plates = [name for name in archive.namelist() if sliced.fullmatch(name)]
            if plates != [PLATE]:
                raise PackageError(
                    f"{path.name} must hold one sliced plate, the first; export one plate"
                )
            if archive.getinfo(PLATE).file_size > MAX_GCODE:
                raise PackageError(f"{path.name} is too large")
            with archive.open(PLATE) as source, target.open("wb") as out:
                shutil.copyfileobj(source, out)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as error:
        raise PackageError(f"{path.name} is damaged or is not a {SUFFIX}") from error


def printer_model(path: Path) -> str | None:
    """The printer the G-code was sliced for, if it says."""
    found = None
    try:
        with zipfile.ZipFile(path) as archive, archive.open(PLATE) as gcode:
            for line in gcode:  # near the end of the file, with the other settings
                if line.startswith(b"; printer_model = "):
                    found = line.split(b"=", 1)[1].decode("utf-8", "replace").strip().strip('"')
    except (KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as error:
        raise PackageError(f"{path.name} is damaged or is not a sliced {SUFFIX}") from error
    return found or None
