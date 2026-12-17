"""Warnings worth reading before slicing or printing."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

ERROR, WARNING, INFO = "error", "warning", "info"

PLATE_TEMPERATURES = {
    "Textured PEI Plate": "textured_plate_temp",
    "High Temp Plate": "hot_plate_temp",
    "Cool Plate": "cool_plate_temp",
    "Engineering Plate": "eng_plate_temp",
    "Textured Cool Plate": "textured_cool_plate_temp",
    "Supertack Plate": "supertack_plate_temp",
    "Graphic Effect Plate": "graphic_effect_plate_temp",
}

MIN_OVERHANG_AREA = 50.0  # mm², smaller ledges print without help
MIN_CONTACT_AREA = 100.0  # mm²
MAX_SLENDERNESS = 5.0  # height over the side of a square with the contact area
MAX_BED_DIFFERENCE = 25  # °C between materials sharing one bed


@dataclass(frozen=True)
class Notice:
    severity: str  # ERROR, WARNING or INFO
    code: str
    message: str
    suggestion: str = ""
    changes: Mapping[str, str] = field(default_factory=dict)  # process overrides to apply


def check(
    triangles: np.ndarray | None,
    bed: tuple[float, float, float],
    process: Mapping,
    filaments: Sequence[Mapping],
    plate: str,
) -> list[Notice]:
    """All warnings, most severe first.

    triangles: (faces, 3, 3) in mm, in printing orientation, or None.
    process: the resolved process profile with the user's overrides merged in.
    filaments: resolved profiles of only the toolheads that will print.
    """
    notices = check_materials(filaments, plate)
    if triangles is not None and len(triangles):
        notices += check_model(triangles, bed, process)
    order = (ERROR, WARNING, INFO)
    return sorted(notices, key=lambda notice: order.index(notice.severity))


def check_model(
    triangles: np.ndarray, bed: tuple[float, float, float], process: Mapping
) -> list[Notice]:
    """Size, mesh, overhang and bed adhesion problems of one model."""
    triangles = np.asarray(triangles, np.float64)
    low = triangles.min(axis=(0, 1))
    high = triangles.max(axis=(0, 1))
    size = high - low
    notices = []

    if size[0] > bed[0] or size[1] > bed[1] or size[2] > bed[2]:
        notices.append(
            Notice(
                ERROR,
                "too-large",
                f"The model is {size[0]:.0f} × {size[1]:.0f} × {size[2]:.0f} mm, larger than "
                f"the {bed[0]:.0f} × {bed[1]:.0f} × {bed[2]:.0f} mm print volume.",
                "Scale it down, rotate it or cut it into parts.",
            )
        )

    boundary, shared = open_edges(triangles)
    if boundary or shared:
        notices.append(
            Notice(
                WARNING,
                "not-watertight",
                f"The mesh is not watertight: {boundary} open and {shared} over-shared edges. "
                "Walls may be missing from the slice.",
                "Repair the model, then check the layer preview.",
            )
        )

    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    doubled = np.linalg.norm(cross, axis=1)
    areas = doubled / 2
    up = cross[:, 2] / np.maximum(doubled, 1e-12)
    # A mesh wound inside out has negative volume; turn its normals back.
    if np.einsum("ij,ij->", triangles[:, 0] - low, cross) < 0:
        up = -up
    on_bed = (triangles[:, :, 2] < low[2] + 0.05).all(axis=1)

    if str(process.get("enable_support", "0")) != "1":
        angle = float(process.get("support_threshold_angle", 30)) or 30
        steep = (up < -math.cos(math.radians(angle))) & ~on_bed
        area = areas[steep].sum()
        if area >= MIN_OVERHANG_AREA:
            notices.append(
                Notice(
                    WARNING,
                    "overhang",
                    f"{area:.0f} mm² of the model overhangs below {angle:.0f}° and may sag "
                    "without support (short bridges can be fine).",
                    "Enable support, or rotate the model.",
                    {"enable_support": "1"},
                )
            )

    brim = process.get("brim_type", "auto_brim")
    if brim in ("auto_brim", "no_brim"):
        contact = areas[on_bed].sum()
        tall = contact > 0 and size[2] / math.sqrt(contact) > MAX_SLENDERNESS
        if contact < MIN_CONTACT_AREA or tall:
            what = "Tall, thin part" if tall else "Very little contact with the bed"
            notices.append(
                Notice(
                    WARNING if brim == "no_brim" else INFO,
                    "adhesion",
                    f"{what}: {contact:.0f} mm² on the plate for {size[2]:.0f} mm of height.",
                    "Add an outer brim.",
                    {"brim_type": "outer_only", "brim_width": "5"},
                )
            )
    return notices


def open_edges(triangles: np.ndarray) -> tuple[int, int]:
    """Edges used by one face, and by more than two. Both are zero for a closed mesh."""
    corners = np.round(np.asarray(triangles, np.float64).reshape(-1, 3), 4) + 0.0  # -0.0 -> 0.0
    packed = np.ascontiguousarray(corners).view([("v", "V24")])["v"].ravel()
    _, ids = np.unique(packed, return_inverse=True)
    faces = ids.reshape(-1, 3).astype(np.int64)
    # Faces collapsed to a line or point carry no surface.
    faces = faces[
        (faces[:, 0] != faces[:, 1])
        & (faces[:, 1] != faces[:, 2])
        & (faces[:, 2] != faces[:, 0])
    ]
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    _, uses = np.unique(edges[:, 0] * len(corners) + edges[:, 1], return_counts=True)
    return int((uses == 1).sum()), int((uses > 2).sum())


def check_materials(filaments: Sequence[Mapping], plate: str) -> list[Notice]:
    """Plate and material combinations that are likely to fail."""
    notices = []
    temperature_key = PLATE_TEMPERATURES.get(plate)
    beds: dict[str, float] = {}
    bonding: dict[str, str] = {}
    for filament in filaments:
        material = _first(filament, "filament_type", "Unknown")
        bonding[material] = _first(filament, "filament_adhesiveness_category", "")
        if not temperature_key:
            continue
        temperature = _first(filament, temperature_key, None)
        if temperature is None:
            continue
        if float(temperature) <= 0:
            usable = [
                name
                for name, key in PLATE_TEMPERATURES.items()
                if float(_first(filament, key, 0)) > 0
            ]
            notices.append(
                Notice(
                    ERROR,
                    "plate",
                    f"{material} is not meant for the {plate}: its bed temperature is 0 °C.",
                    f"Fit one of: {', '.join(usable)}." if usable else "Choose another filament.",
                )
            )
        else:
            beds[material] = float(temperature)

    if beds and max(beds.values()) - min(beds.values()) >= MAX_BED_DIFFERENCE:
        wanted = ", ".join(f"{name} {value:.0f} °C" for name, value in beds.items())
        notices.append(
            Notice(
                WARNING,
                "bed-temperatures",
                f"These materials want very different bed temperatures ({wanted}); "
                "one of them may warp or soften.",
                "Print materials with similar bed temperatures together.",
            )
        )
    if len({category for category in bonding.values() if category}) > 1:
        notices.append(
            Notice(
                INFO,
                "bonding",
                f"{' and '.join(bonding)} bond poorly to each other, so joins between them "
                "are weak. That suits removable supports, not one solid part.",
            )
        )
    return notices


def _first(profile: Mapping, key: str, default):
    """Filament settings are one-item lists of strings."""
    value = profile.get(key, default)
    if isinstance(value, list):
        return value[0] if value else default
    return value
