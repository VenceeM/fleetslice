"""Everything worth telling the user about the plate before slicing."""

from collections.abc import Callable, Mapping

from fleetslice import checks, scene

LAYOUT = "layout"


def gather(
    plate: scene.Plate,
    process: Mapping,
    filament: Callable[[int], Mapping],
    plate_type: str,
    cache: dict | None = None,
) -> list[checks.Notice]:
    """Layout problems first, then the checks, each listed once with the objects concerned.

    filament returns the resolved profile loaded in a toolhead. cache keeps per-object
    results between calls, as moving an object does not change them.
    """
    if not plate.objects:
        return []
    cache = {} if cache is None else cache
    bed = (plate.bed.width, plate.bed.depth, plate.bed.height)
    notices = [
        checks.Notice(checks.ERROR, LAYOUT, f"{problem}.", "Move it or use Arrange.")
        for problem in plate.problems()
    ]
    try:
        plate.tower_area(process)
    except ValueError as error:
        notices.append(checks.Notice(checks.ERROR, LAYOUT, str(error)))
    heads = scene.used_toolheads(plate.objects, process)
    notices += checks.check(None, bed, process, [filament(head) for head in heads], plate_type)

    settings = tuple(
        process.get(key)
        for key in ("enable_support", "support_threshold_angle", "brim_type")
    )
    found: dict[str, tuple[checks.Notice, list[str]]] = {}
    for item in plate.objects:
        own = tuple(sorted(item.settings.items()))
        key = (id(item.triangles), item.rotation, item.scale, item.mirrored, bed, settings, own)
        kept = cache.get(key)
        # The mesh is stored too, so that a reused id cannot return another object's result.
        if kept is None or kept[0] is not item.triangles:
            found_now = checks.check(
                item.placed(), bed, {**process, **item.settings}, [], plate_type
            )
            kept = cache[key] = item.triangles, found_now
        for notice in kept[1]:
            found.setdefault(notice.code, (notice, []))[1].append(item.name)
    for notice, names in found.values():
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        notices.append(checks.Notice(
            notice.severity, notice.code, f"{shown}: {notice.message}",
            notice.suggestion, notice.changes,
        ))
    order = (checks.ERROR, checks.WARNING, checks.INFO)
    return sorted(notices, key=lambda notice: order.index(notice.severity))
