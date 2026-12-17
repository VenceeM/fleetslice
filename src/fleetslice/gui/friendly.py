"""Turn error text into words a beginner can act on."""

# (words found in the error, what happened and what to do). First match wins.
_RULES = (
    (("missing host", "error while loading shared libraries"),
     "The slicing program cannot start because this computer is missing a system library. "
     "“Details…” names it and how to install it."),
    (("snapmaker orca was not found", "no snapmaker profiles", "no bbl profiles"),
     "The slicing program was not found. Use “Locate Orca…” (or Help ▸ Setup) to choose it."),
    (("could not start",),
     "The slicing program would not start. Use Help ▸ Setup to choose it again."),
    (("bed temperature",),
     "This filament cannot be printed on the chosen plate. Pick another plate or filament."),
    (("outside", "off the bed", "out of range of the bed", "beyond the"),
     "Something does not fit on the plate. Press Arrange, or move or scale the object."),
    (("overlap", "collide", "conflict"),
     "Objects are too close together. Press Arrange, or move them apart."),
    (("nothing to", "no object", "empty layer", "no layers", "floating"),
     "Part of the model cannot be printed as it stands. Use Lay flat so it rests on the plate, "
     "or turn on support."),
    (("layer height", "line width", "too large for", "too small for"),
     "A setting does not suit this nozzle. Reset the settings to the preset and try again."),
    (("no space left", "disk full"),
     "The disk is full. Free some space and slice again."),
    (("permission denied",),
     "The file or folder may not be opened. Choose another place, or check its permissions."),
)


def explain(message: str) -> str:
    """A plain explanation with a next step, or the message itself if none is known."""
    lower = message.lower()
    for words, plain in _RULES:
        if any(word in lower for word in words):
            return plain
    if lower.startswith("slicing failed"):
        return ("The model could not be sliced. Check that it lies flat on the plate, reset "
                "the settings to the preset, and try again.")
    return message
