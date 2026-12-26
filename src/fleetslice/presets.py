"""Named setting presets, project files and prices, saved as JSON."""

import json
import math
import os
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fleetslice import config, cut, mesh, paint, scene, schema
from fleetslice.costs import Prices


class PresetError(Exception):
    """A settings or project file could not be read."""


@dataclass(frozen=True)
class Preset:
    printer: str
    process: str
    plate: str
    filaments: tuple[str, ...]  # one per toolhead
    colours: tuple[str, ...]  # "#RRGGBB", matching filaments
    toolhead: int = 1
    overrides: Mapping[str, str] = field(default_factory=dict)
    filament_overrides: tuple[Mapping[str, str], ...] = ()  # one per toolhead, or none


@dataclass(frozen=True)
class Placement:
    """Where one object of a project sits on the plate."""

    model: int  # index into Project.models
    part: int  # which object inside that file
    name: str
    x: float
    y: float
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    mirrored: tuple[bool, bool, bool] = (False, False, False)
    toolhead: int = 1
    paint: Mapping[int, str] = field(default_factory=dict)  # PlateObject.paint
    settings: Mapping[str, str] = field(default_factory=dict)  # PlateObject.settings
    cuts: tuple[cut.Step, ...] = ()  # applied to the model's object, in order
    plate: int = 0  # counting from 0


@dataclass(frozen=True)
class Project:
    settings: Preset
    models: tuple[Path, ...] = ()
    objects: tuple[Placement, ...] = ()  # empty: lay the models out afresh


def last_file() -> Path:
    return config.config_file().with_name("last-settings.json")


def _data(preset: Preset) -> dict:
    return asdict(preset) | {
        "overrides": dict(preset.overrides),
        "filament_overrides": [dict(values) for values in preset.filament_overrides],
    }


def save_last(preset: Preset) -> None:
    _write(last_file(), _data(preset))


def load_last() -> Preset | None:
    try:
        return _preset(_read(last_file()))
    except PresetError:
        return None


def presets_file() -> Path:
    return config.config_file().with_name("presets.json")


def prices_file() -> Path:
    return config.config_file().with_name("prices.json")


def load_presets() -> dict[str, Preset]:
    """Saved presets. Damaged entries are skipped; a damaged file reads as empty."""
    try:
        data = _read(presets_file())
    except PresetError:
        return {}
    found = {}
    for name, fields in data.items():
        try:
            found[name] = _preset(fields)
        except PresetError:
            continue
    return found


def save_preset(name: str, preset: Preset) -> None:
    data = _existing()
    data[name] = _data(preset)
    _write(presets_file(), data)


def delete_preset(name: str) -> None:
    data = _existing()
    if data.pop(name, None) is not None:
        _write(presets_file(), data)


def save_project(path: Path, project: Project) -> None:
    """Model paths inside the project's folder are stored relative, so it can be moved."""
    folder = path.resolve().parent
    models = []
    for model in project.models:
        model = model.resolve()
        inside = model.is_relative_to(folder)
        models.append(model.relative_to(folder).as_posix() if inside else str(model))
    settings = _data(project.settings)
    objects = [
        asdict(p) | {"paint": dict(p.paint), "settings": dict(p.settings)}
        for p in project.objects
    ]
    _write(path, {"version": 1, "settings": settings, "models": models, "objects": objects})


def load_project(path: Path) -> Project:
    """Read a project. Models may be missing; the caller should check they exist."""
    data = _read(path)
    models = data.get("models", [])
    if not isinstance(models, list) or not all(isinstance(model, str) for model in models):
        raise PresetError(f"{path.name}: the model list is damaged")
    try:
        objects = tuple(_placement(item, len(models)) for item in data.get("objects", []))
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
        raise PresetError(f"{path.name}: the object layout is damaged") from error
    return Project(
        _preset(data.get("settings")), tuple(path.parent / model for model in models), objects
    )


def _placement(fields, models: int) -> Placement:
    def triple(key: str, kind: type) -> tuple:
        values = tuple(kind(value) for value in fields[key])
        if len(values) != 3:
            raise ValueError(key)
        return values

    placement = Placement(
        int(fields["model"]),
        int(fields["part"]),
        str(fields["name"]),
        float(fields["x"]),
        float(fields["y"]),
        triple("rotation", float),
        triple("scale", float),
        triple("mirrored", bool),
        int(fields["toolhead"]),
        {int(face): paint.normalise(code) for face, code in fields.get("paint", {}).items()},
        schema.object_values(fields.get("settings", {})),
        tuple(cut.Step.from_data(step) for step in fields.get("cuts", [])),
        min(max(int(fields.get("plate", 0)), 0), 99),
    )
    numbers = [placement.x, placement.y, *placement.rotation, *placement.scale]
    if not (
        0 <= placement.model < models
        and placement.part >= 0
        and all(math.isfinite(value) and abs(value) <= 1e5 for value in numbers)
        and min(placement.scale) > 0
        and 1 <= placement.toolhead <= scene.TOOLHEADS
        and all(0 <= face < mesh.MAX_TRIANGLES for face in placement.paint)
        and len(placement.cuts) <= cut.MAX_STEPS
    ):
        raise ValueError("placement")
    return placement


def load_prices() -> Prices:
    """Saved prices, or the defaults if none are saved or the file is damaged."""
    try:
        data = _read(prices_file())
        prices = Prices(
            per_kg=tuple(float(value) for value in data["per_kg"]),
            per_kwh=float(data["per_kwh"]),
            watts=float(data["watts"]),
        )
    except (PresetError, KeyError, TypeError, ValueError):
        return Prices()
    return prices


def save_prices(prices: Prices) -> None:
    _write(prices_file(), asdict(prices))


def _preset(fields) -> Preset:
    try:
        texts = [fields[key] for key in ("printer", "process", "plate")]
        filaments, colours = fields["filaments"], fields["colours"]
        overrides = fields.get("overrides", {})
        toolhead = fields.get("toolhead", 1)
        lists = isinstance(filaments, list) and isinstance(colours, list)
        if not (
            lists
            and len(filaments) == len(colours) > 0
            and all(isinstance(value, str) for value in [*texts, *filaments, *colours])
            and isinstance(toolhead, int)
            and 1 <= toolhead <= len(filaments)
            and all(isinstance(value, str) for value in overrides.values())
        ):
            raise PresetError("damaged preset")
        # Only known settings in range are kept: the engine would take any, even G-code.
        kept = schema.process_values(overrides)
        per_head = fields.get("filament_overrides", [])
        if not isinstance(per_head, list | tuple) or len(per_head) > len(filaments):
            raise PresetError("damaged preset")
        return Preset(
            *texts, tuple(filaments), tuple(colours), toolhead, kept,
            tuple(schema.filament_values(values) for values in per_head),
        )
    except (KeyError, TypeError, AttributeError) as error:
        raise PresetError("damaged preset") from error


def _existing() -> dict:
    """The presets file before changing it, keeping a copy of one that cannot be read."""
    path = presets_file()
    try:
        return _read(path)
    except PresetError:
        if path.exists():
            path.replace(path.with_suffix(".corrupt"))
        return {}


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise PresetError(f"cannot read {path.name}: {error}") from error
    if not isinstance(data, dict):
        raise PresetError(f"{path.name} is not a settings file")
    return data


def _write(path: Path, data: dict) -> None:
    """Write beside the target, then swap, so a crash cannot leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
