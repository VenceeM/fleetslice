"""Slice with an installed Snapmaker Orca or OrcaSlicer."""

import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from platformdirs import user_data_path

from printbridge import checks, scene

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

    model: Path | scene.Plate  # a file the engine arranges, or a plate sliced as laid out
    machine: str
    process: str
    filaments: tuple[str, ...]  # one per toolhead
    colours: tuple[str, ...]  # "#RRGGBB", matching filaments
    toolhead: int = 1  # prints a model file, counting from 1; plate objects carry their own
    plate: str | None = None
    overrides: Mapping[str, str] = field(default_factory=dict)  # process settings


def bed_of(machine: dict) -> tuple[float, float, float]:
    """Width, depth and height of the print volume in mm."""
    corners = [tuple(map(float, c.split("x"))) for c in machine["printable_area"]]
    xs, ys = zip(*corners, strict=True)
    return max(xs) - min(xs), max(ys) - min(ys), float(machine["printable_height"])


def slice_arguments(profiles: Profiles, job: Job, work: Path) -> list[str]:
    """Write the chosen profiles into work and return the engine's arguments.

    Raises EngineError if a scene.Plate cannot be printed as laid out.
    """
    machine = profiles.resolve("machine", job.machine)
    process = profiles.resolve("process", job.process) | dict(job.overrides)
    # The command line assumes a Cool Plate, which runs the bed far colder than the
    # plate the printer ships with, so always say which plate is fitted.
    plate = job.plate or machine.get("default_bed_type")
    if plate:
        process["curr_bed_type"] = plate
    if isinstance(job.model, scene.Plate):
        model_arguments = _plate_arguments(job, process, work)
    else:
        model_arguments = [
            "--load-filament-ids", str(job.toolhead), "--arrange", "1", str(job.model)
        ]

    def write(name: str, settings: dict) -> str:
        file = work / f"{name}.json"
        file.write_text(json.dumps(settings), encoding="utf-8")
        return str(file)

    if plate:
        _check_bed(profiles, job, process, plate)

    filaments = []
    for number, (name, colour) in enumerate(zip(job.filaments, job.colours, strict=True), 1):
        settings = profiles.resolve("filament", name)
        settings |= {"filament_colour": [colour], "default_filament_colour": [colour]}
        filaments.append(write(f"filament{number}", settings))

    return [
        "--load-settings", f"{write('machine', machine)};{write('process', process)}",
        "--load-filaments", ";".join(filaments),
        "--slice", "0",
        "--outputdir", str(work),
        *model_arguments,
    ]


def _check_bed(profiles: Profiles, job: Job, process: dict, plate: str) -> None:
    """The engine would slice a material its plate cannot take with the bed off (M190 S0)."""
    key = checks.PLATE_TEMPERATURES.get(plate)
    if not key:
        return
    if isinstance(job.model, scene.Plate):
        heads = scene.used_toolheads(job.model.objects, process)
    else:
        heads = [job.toolhead]
    for head in heads:
        if not 1 <= head <= len(job.filaments):
            continue  # reported by the plate checks
        name = job.filaments[head - 1]
        value = profiles.resolve("filament", name).get(key)
        if value and float(value[0]) <= 0:
            raise EngineError(f"{name} cannot be printed on the {plate}; choose another plate")


def _plate_arguments(job: Job, process: dict, work: Path) -> list[str]:
    """Export the plate into work and set the tower position in process."""
    plate = job.model
    problems = plate.problems()
    # The engine silently leaves out objects that are wholly off the bed, so refuse here.
    if problems:
        raise EngineError("; ".join(problems))
    if max(o.toolhead for o in plate.objects) > len(job.filaments):
        raise EngineError("a toolhead in use has no filament chosen")
    if "wipe_tower_x" not in job.overrides:
        try:
            position = plate.tower_position(process)
        except ValueError as error:
            raise EngineError(str(error)) from error
        if position:
            process["wipe_tower_x"], process["wipe_tower_y"] = ([f"{v:.3f}"] for v in position)
    exported = work / "plate.3mf"
    scene.export_3mf(plate, exported)
    return ["--arrange", "0", str(exported)]


def failure_reason(work: Path) -> str | None:
    """The engine's own explanation of a failed slice, if it left one."""
    try:
        result = json.loads((work / "result.json").read_text(encoding="utf-8"))
        return None if result["return_code"] == 0 else result["error_string"].strip()
    except (OSError, ValueError, KeyError):
        return None
