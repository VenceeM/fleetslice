"""Slice with Snapmaker Orca, and for Bambu Lab printers with OrcaSlicer."""

import json
import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from platformdirs import user_data_path

from fleetslice import checks, paint, scene, schema

VENDOR = "Snapmaker"
BAMBU_VENDOR = "BBL"
# The Bambu Lab printers that are offered; each was checked by slicing with OrcaSlicer 2.4.2.
BAMBU_MODELS = ("Bambu Lab A1 mini", "Bambu Lab P1S", "Bambu Lab P2S")
PACKAGE = "print.gcode.3mf"  # what the engine is told to export for a Bambu Lab printer
# Profiles name the plate types they refuse with these; the G-code setting calls it otherwise.
_PLATE_ALIASES = {"Smooth Cool Plate": "Cool Plate"}
KINDS = ("machine", "process", "filament")
# Set by fleetslice itself, never taken from a preset or project.
_INTERNAL = ("wipe_tower_x", "wipe_tower_y")


class EngineError(Exception):
    """The slicing engine is missing or its profiles cannot be read."""


# Process settings that describe support.
SUPPORT_SETTINGS = frozenset({
    "enable_support", "support_type", "support_threshold_angle", "support_filament",
    "support_interface_filament", "support_top_z_distance", "support_bottom_z_distance",
    "support_interface_spacing", "support_interface_top_layers",
    "support_interface_bottom_layers", "support_interface_pattern",
    "independent_support_layer_height",
})


def valid_support_setting(key: str, value: object) -> bool:
    """Whether key is a support setting and value is safe to hand to the engine."""
    return key in SUPPORT_SETTINGS and schema.valid(key, value)


@dataclass(frozen=True)
class Support:
    """Support choices. Toolhead 0 leaves the engine to use whichever is loaded."""

    enabled: bool = True
    type: str = "tree(auto)"  # or "normal(auto)"
    threshold_angle: int = 30  # degrees from horizontal
    body_toolhead: int = 0
    interface_toolhead: int = 0
    interface_gap: float | None = None  # mm; None picks it from the materials

    def overrides(
        self, filament_types: Sequence[str] = (), model_toolheads: Sequence[int] = (1,)
    ) -> dict[str, str]:
        """Process overrides for these choices.

        filament_types holds the material in each toolhead ("PLA", "PETG"). An interface of
        another material than the model does not bond, so it touches the model and is solid;
        the same material needs an air gap to come off. Raises ValueError for bad choices.
        """
        if not self.enabled:
            return {"enable_support": "0"}
        body, interface = self.body_toolhead, self.interface_toolhead
        separable = bool(filament_types) and 0 < interface <= len(filament_types) and all(
            filament_types[interface - 1] != filament_types[head - 1]
            for head in model_toolheads
        )
        if separable and not body:
            body = model_toolheads[0]  # or the body might print in the interface material
        gap = self.interface_gap
        if gap is None:
            gap = 0.0 if separable else 0.2
        settings = {
            "enable_support": "1",
            "support_type": self.type,
            "support_threshold_angle": str(self.threshold_angle),
            "support_filament": str(body),
            "support_interface_filament": str(interface),
            "support_top_z_distance": f"{gap:g}",
            "support_bottom_z_distance": f"{gap:g}",
            "support_interface_spacing": "0" if separable else "0.5",
            "support_interface_pattern": "rectilinear_interlaced" if separable else "auto",
            "independent_support_layer_height": "0",
        }
        for key, value in settings.items():
            if not valid_support_setting(key, value):
                raise ValueError(f"invalid {key}: {value}")
        return settings


def find_executable(chosen: str | None = None) -> Path:
    """Use the chosen path, then FLEETSLICE_ORCA, then PATH and standard installs."""
    explicit = chosen or os.environ.get("FLEETSLICE_ORCA")
    if explicit:
        candidates = [explicit]
    else:
        unpacked = user_data_path("fleetslice", appauthor=False) / "engine/squashfs-root/AppRun"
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


def find_profiles(executable: Path, vendor: str = VENDOR) -> Path:
    """Locate the vendor profiles shipped beside the engine."""
    for folder in list(executable.parents)[:3]:
        for relative in ("resources/profiles", "Resources/profiles"):
            profiles = folder / relative / vendor
            # OrcaSlicer 2.5 packs its profiles into one file, which cannot be read here.
            if (profiles / "machine").is_dir():
                return profiles
    raise EngineError(f"no {vendor} profiles found near {executable}")


def find_bambu_executable(chosen: str | None = None) -> Path | None:
    """OrcaSlicer, for Bambu Lab printers: FLEETSLICE_BAMBU_ORCA, else the usual places.

    chosen is tried first but is passed over if it cannot slice for Bambu Lab printers.
    """
    explicit = os.environ.get("FLEETSLICE_BAMBU_ORCA")
    unpacked = user_data_path("fleetslice", appauthor=False) / "engine-bambu/squashfs-root/AppRun"
    candidates = [chosen, explicit] if explicit else [
        chosen,
        unpacked,
        shutil.which("orca-slicer"),
        "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
        r"C:\Program Files\OrcaSlicer\orca-slicer.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            try:
                root = find_profiles(Path(candidate).resolve(), BAMBU_VENDOR)
            except EngineError:
                continue
            # Snapmaker Orca has some Bambu Lab profiles too, but no P2S, and cannot slice
            # for the A1 mini.
            if (root / "machine" / "Bambu Lab P2S 0.4 nozzle.json").is_file():
                return Path(candidate)
    return None


class Profiles:
    def __init__(self, root: Path, models: Sequence[str] = ()) -> None:
        """models, if given, limits the printers offered to these printer models.

        OrcaSlicer's shared filament library, beside root, is read for what profiles inherit
        from it; its own entries are not offered.
        """
        self._models = tuple(models)
        self._by_name: dict[str, dict[str, dict]] = {kind: {} for kind in KINDS}
        for kind in KINDS:
            for file in (root / kind).rglob("*.json"):
                data = json.loads(file.read_text(encoding="utf-8-sig"))
                self._by_name[kind][data.get("name", file.stem)] = data
        self._library: set[str] = set()
        for file in (root.parent / "OrcaFilamentLibrary" / "filament").rglob("*.json"):
            data = json.loads(file.read_text(encoding="utf-8-sig"))
            name = data.get("name", file.stem)
            if name not in self._by_name["filament"]:
                self._by_name["filament"][name] = data
                self._library.add(name)

    def names(self, kind: str, printer: str | None = None) -> list[str]:
        """Selectable profiles, limited to those that support the printer if given."""
        found = []
        for name, data in self._by_name[kind].items():
            if data.get("instantiation") != "true":
                continue
            if kind == "filament" and name in self._library:
                continue
            if kind == "machine" and self._models:
                if self.resolve(kind, name).get("printer_model") not in self._models:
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
class Engine:
    """A slicing program and the printer profiles that come with it."""

    executable: Path
    profiles: Profiles


def load_engines(chosen: str | None = None) -> list[Engine]:
    """Snapmaker Orca's printers, then OrcaSlicer's Bambu Lab ones, whichever are installed.

    Raises EngineError if there is neither.
    """
    engines, problem = [], None
    try:
        executable = find_executable(chosen)
        engines.append(Engine(executable, Profiles(find_profiles(executable))))
    except EngineError as error:
        problem = error
    if bambu := find_bambu_executable(chosen):
        root = find_profiles(bambu.resolve(), BAMBU_VENDOR)
        engines.append(Engine(bambu, Profiles(root, BAMBU_MODELS)))
    if not engines:
        raise problem
    return engines


def engine_for(engines: Sequence[Engine], machine: str) -> Engine:
    for found in engines:
        if machine in found.profiles.names("machine"):
            return found
    raise EngineError(f"no installed slicing engine has the printer {machine}")


def is_bambu(machine: Mapping) -> bool:
    return str(machine.get("printer_model", "")).startswith("Bambu Lab")


def toolheads_of(machine: Mapping) -> int:
    """How many filaments one print can use.

    One on a Bambu Lab printer: printing several colours from an AMS is not offered.
    """
    return 1 if is_bambu(machine) else scene.TOOLHEADS


def _model_of(profiles: Profiles, machine: Mapping) -> dict:
    """The printer model's own file, which names its default and unusable plates."""
    return profiles.resolve("machine", machine["printer_model"]) if is_bambu(machine) else {}


def default_plate(profiles: Profiles, machine: Mapping) -> str | None:
    return machine.get("default_bed_type") or _model_of(profiles, machine).get("default_bed_type")


def plates_for(profiles: Profiles, machine: Mapping) -> list[str]:
    """The build plates that can be chosen for this printer."""
    if not is_bambu(machine):
        return ["Textured PEI Plate", "High Temp Plate", "Cool Plate", "Engineering Plate"]
    refused = str(_model_of(profiles, machine).get("not_support_bed_type", "")).split(";")
    refused = {_PLATE_ALIASES.get(name, name) for name in refused}
    every = ["Textured PEI Plate", "High Temp Plate", "Cool Plate", "Engineering Plate",
             "Textured Cool Plate", "Supertack Plate"]
    return [name for name in every if name not in refused]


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
    filament_overrides: tuple[Mapping[str, str], ...] = ()  # one per toolhead, or none


def bed_of(machine: dict) -> tuple[float, float, float]:
    """Width, depth and height of the print volume in mm."""
    corners = [tuple(map(float, c.split("x"))) for c in machine["printable_area"]]
    xs, ys = zip(*corners, strict=True)
    return max(xs) - min(xs), max(ys) - min(ys), float(machine["printable_height"])


def slice_arguments(profiles: Profiles, job: Job, work: Path) -> list[str]:
    """Write the chosen profiles into work and return the engine's arguments.

    Raises EngineError if a scene.Plate cannot be printed as laid out, or for a setting
    that is unknown or out of range.
    """
    machine = profiles.resolve("machine", job.machine)
    bambu = is_bambu(machine)
    if bambu:
        job = _single_filament(job, machine)
    _check_settings(job, machine)
    process = profiles.resolve("process", job.process) | dict(job.overrides)
    if bambu:
        process["support_filament"] = process["support_interface_filament"] = "0"
    # The command line assumes a Cool Plate, which runs the bed far colder than the
    # plate the printer ships with, so always say which plate is fitted.
    plate = job.plate or default_plate(profiles, machine)
    if plate:
        process["curr_bed_type"] = plate
    _pin_support(profiles, job, process)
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
        if number <= len(job.filament_overrides):
            try:
                settings = schema.with_filament_overrides(
                    settings, job.filament_overrides[number - 1],
                    checks.PLATE_TEMPERATURES.get(plate),
                )
            except ValueError as error:
                raise EngineError(f"Toolhead {number}: {error}") from error
        settings |= {"filament_colour": [colour], "default_filament_colour": [colour]}
        filaments.append(write(f"filament{number}", settings))

    return [
        "--load-settings", f"{write('machine', machine)};{write('process', process)}",
        "--load-filaments", ";".join(filaments),
        "--slice", "0",
        "--outputdir", str(work),
        *(["--export-3mf", PACKAGE] if bambu else []),
        *model_arguments,
    ]


def _single_filament(job: Job, machine: Mapping) -> Job:
    """The job as a Bambu Lab printer prints it: one filament, on that printer's own bed."""
    if len(job.filaments) != 1:
        raise EngineError("this printer is sliced for one filament")
    model = job.model
    if isinstance(model, scene.Plate):
        objects = [replace(item, toolhead=1, paint={}) for item in model.objects]
        model = scene.Plate(scene.Bed.from_machine(machine), objects)
    return replace(job, model=model, toolhead=1)


def output_file(work: Path) -> Path | None:
    """The file to print: the Bambu package if one was exported, else the G-code."""
    package = work / PACKAGE
    if package.is_file():
        return package
    return next(iter(sorted(work.glob("*.gcode"))), None)


def _check_settings(job: Job, machine: dict) -> None:
    """Refuse whatever the schema does not allow, wherever the job came from."""
    changes = {k: v for k, v in job.overrides.items() if k not in _INTERNAL}
    problems = schema.printer_problems(changes, machine)
    if isinstance(job.model, scene.Plate):
        for item in job.model.objects:
            own = schema.printer_problems(item.settings, machine)
            own += [f"{k} cannot be set for one object" for k in item.settings
                    if k in schema.BY_KEY and not schema.BY_KEY[k].per_object]
            problems += [f"{item.name}: {problem}" for problem in own]
    if problems:
        raise EngineError("; ".join(problems))


def _model_heads(job: Job) -> list[int]:
    if not isinstance(job.model, scene.Plate):
        return [job.toolhead]
    return sorted(set().union(*(paint.used(item) for item in job.model.objects)))


def _pin_support(profiles: Profiles, job: Job, process: dict) -> None:
    """Support left to "whichever is loaded" must not switch between materials.

    The engine would print it partly in each of them, which does not hold together.
    """
    objects = job.model.objects if isinstance(job.model, scene.Plate) else []
    if not scene.support_enabled(process, objects):
        return
    try:
        body = int(process.get("support_filament", 0))
        interface = int(process.get("support_interface_filament", 0))
    except ValueError:
        raise EngineError("the support toolheads must be numbers") from None
    if body and interface:
        return
    model = _model_heads(job)
    materials = set()
    for head in {*model, body, interface} - {0}:
        if 1 <= head <= len(job.filaments):
            name = job.filaments[head - 1]
            materials.add(str(profiles.resolve("filament", name).get("filament_type", name)))
    if len(materials) > 1 and model:
        body = body or model[0]
        process["support_filament"] = str(body)
        process["support_interface_filament"] = str(interface or body)


def _check_bed(profiles: Profiles, job: Job, process: dict, plate: str) -> None:
    """The engine would slice a material its plate cannot take with the bed off (M190 S0)."""
    key = checks.PLATE_TEMPERATURES.get(plate)
    if not key:
        return
    if isinstance(job.model, scene.Plate):
        heads = scene.used_toolheads(job.model.objects, process)
    else:
        support = ("support_filament", "support_interface_filament")
        heads = [job.toolhead]
        if str(process.get("enable_support")) == "1":
            heads += [int(process[key]) for key in support if int(process.get(key, 0))]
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
    heads = scene.used_toolheads(plate.objects, process)
    if max(heads) > len(job.filaments):
        raise EngineError("a toolhead in use has no filament chosen")
    if len(heads) > 1 and str(process.get("enable_prime_tower", "1")) == "1":
        # The engine refuses a prime tower between objects layered differently.
        for key in ("layer_height", "raft_layers"):
            if len({item.settings.get(key, str(process.get(key))) for item in plate.objects}) > 1:
                raise EngineError(
                    f"with a prime tower, every object needs the same "
                    f"{schema.BY_KEY[key].label.lower()}"
                )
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
