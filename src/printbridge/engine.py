"""Slice with an installed Snapmaker Orca or OrcaSlicer."""

import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from platformdirs import user_data_path

VENDOR = "Snapmaker"
KINDS = ("machine", "process", "filament")


class EngineError(Exception):
    """The slicing engine is missing or its profiles cannot be read."""


def find_executable(chosen: str | None = None) -> Path:
    """Use the chosen path, then PRINTBRIDGE_ORCA, then PATH and standard installs."""
    explicit = chosen or os.environ.get("PRINTBRIDGE_ORCA")
    if explicit:
        candidates = [explicit]
    else:
        unpacked = user_data_path("printbridge", appauthor=False) / "engine/squashfs-root/AppRun"
        candidates = [
            unpacked,
            shutil.which("snapmaker-orca"),
            shutil.which("orca-slicer"),
            "/Applications/Snapmaker Orca.app/Contents/MacOS/Snapmaker_Orca",
            r"C:\Program Files\Snapmaker_Orca\snapmaker-orca.exe",
        ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise EngineError("Snapmaker Orca was not found")


def find_profiles(executable: Path) -> Path:
    """Locate the vendor profiles shipped beside the engine."""
    for folder in list(executable.parents)[:3]:
        for relative in ("resources/profiles", "Resources/profiles"):
            profiles = folder / relative / VENDOR
            if profiles.is_dir():
                return profiles
    raise EngineError(f"no {VENDOR} profiles found near {executable}")


class Profiles:
    def __init__(self, root: Path) -> None:
        self._by_name: dict[str, dict[str, dict]] = {kind: {} for kind in KINDS}
        for kind in KINDS:
            for file in (root / kind).rglob("*.json"):
                data = json.loads(file.read_text(encoding="utf-8-sig"))
                self._by_name[kind][data.get("name", file.stem)] = data

    def names(self, kind: str, printer: str | None = None) -> list[str]:
        """Selectable profiles, limited to those that support the printer if given."""
        found = []
        for name, data in self._by_name[kind].items():
            if data.get("instantiation") != "true":
                continue
            if printer and printer not in self.resolve(kind, name).get("compatible_printers", []):
                continue
            found.append(name)
        return sorted(found)

    def resolve(self, kind: str, name: str) -> dict:
        """Merge a profile with everything it inherits; the command line needs it whole."""
        chain: list[dict] = []
        seen: set[str] = set()
        current: str | None = name
        while current:
            if current in seen or current not in self._by_name[kind]:
                raise EngineError(f"broken {kind} profile: {current}")
            seen.add(current)
            chain.append(self._by_name[kind][current])
            current = chain[-1].get("inherits")
        merged: dict = {}
        for data in reversed(chain):
            merged.update(data)
        merged.pop("inherits", None)
        return merged


def preferred(names: list[str], prefix: str) -> str | None:
    """The first name starting with prefix, else the first name."""
    return next((name for name in names if name.startswith(prefix)), names[0] if names else None)


@dataclass(frozen=True)
class Job:
    """What to slice and how."""

    model: Path
    machine: str
    process: str
    filaments: tuple[str, ...]  # one per toolhead
    colours: tuple[str, ...]  # "#RRGGBB", matching filaments
    toolhead: int = 1  # which one prints the model, counting from 1
    plate: str | None = None
    overrides: Mapping[str, str] = field(default_factory=dict)  # process settings


def bed_of(machine: dict) -> tuple[float, float, float]:
    """Width, depth and height of the print volume in mm."""
    corners = [tuple(map(float, c.split("x"))) for c in machine["printable_area"]]
    xs, ys = zip(*corners, strict=True)
    return max(xs) - min(xs), max(ys) - min(ys), float(machine["printable_height"])


def slice_arguments(profiles: Profiles, job: Job, work: Path) -> list[str]:
    """Write the chosen profiles into work and return the engine's arguments."""
    machine = profiles.resolve("machine", job.machine)
    process = profiles.resolve("process", job.process) | dict(job.overrides)
    # The command line assumes a Cool Plate, which runs the bed far colder than the
    # plate the printer ships with, so always say which plate is fitted.
    plate = job.plate or machine.get("default_bed_type")
    if plate:
        process["curr_bed_type"] = plate

    def write(name: str, settings: dict) -> str:
        file = work / f"{name}.json"
        file.write_text(json.dumps(settings), encoding="utf-8")
        return str(file)

    filaments = []
    for number, (name, colour) in enumerate(zip(job.filaments, job.colours, strict=True), 1):
        settings = profiles.resolve("filament", name)
        settings |= {"filament_colour": [colour], "default_filament_colour": [colour]}
        filaments.append(write(f"filament{number}", settings))

    return [
        "--load-settings", f"{write('machine', machine)};{write('process', process)}",
        "--load-filaments", ";".join(filaments),
        "--load-filament-ids", str(job.toolhead),
        "--arrange", "1",
        "--slice", "0",
        "--outputdir", str(work),
        str(job.model),
    ]
