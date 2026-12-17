"""Filament settings, one object's settings, and where to cut."""

from collections.abc import Mapping

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QVBoxLayout,
    QWidget,
)

from fleetslice import checks, cut, scene, schema
from fleetslice.gui.settings_panel import SettingsPanel
from fleetslice.gui.widgets import button, combo, hint


def _buttons(dialog: QDialog, ok: str) -> QDialogButtonBox:
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(ok)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class FilamentDialog(QDialog):
    """One toolhead's temperatures, flow and cooling."""

    def __init__(
        self,
        title: str,
        profile: Mapping,
        plate: str,
        overrides: Mapping[str, str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Filament settings")
        self.resize(430, 640)
        column = QVBoxLayout(self)
        column.addWidget(hint(
            f"{title}. Changes apply to this toolhead only and are limited to safe ranges. "
            "Watch the first layer after changing temperatures."
        ))
        self.panel = SettingsPanel(schema.FILAMENT, search=False)
        low, high = schema.nozzle_range(profile)
        self.panel.set_limits(
            lambda s: (low, high) if s.key in schema.NOZZLE_KEYS else (s.low, s.high)
        )
        shown = dict(profile)
        key = checks.PLATE_TEMPERATURES.get(plate, "")
        shown["bed_temperature"] = profile.get(key)
        shown["bed_temperature_initial_layer"] = profile.get(f"{key}_initial_layer")
        if str(profile.get("enable_pressure_advance", ["0"])[0]) != "1":
            shown.pop("pressure_advance", None)  # the profile's number is not used
        self.panel.load(shown, overrides)
        for name in schema.BED_KEYS:
            value = shown.get(name)
            if value is None or float(value[0]) <= 0:
                self.panel.set_available(name, False, f"Not to be printed on the {plate}.")
        column.addWidget(self.panel, 1)
        column.addWidget(button("Reset all to the filament's values", self.panel.reset_all))
        column.addWidget(_buttons(self, "Apply"))

    def values(self) -> dict[str, str]:
        return self.panel.overrides()


class ObjectDialog(QDialog):
    """Settings that one object has to itself."""

    def __init__(
        self,
        item: scene.PlateObject,
        process: Mapping,
        machine: Mapping,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Settings for {item.name}")
        self.resize(430, 640)
        column = QVBoxLayout(self)
        column.addWidget(hint(
            f"Only {item.name} is printed differently. Everything else follows the plate."
        ))
        own = [s for s in schema.PROCESS if s.per_object]
        self.panel = SettingsPanel(own, [t for t in schema.TABS if any(s.tab == t for s in own)])
        self.panel.set_limits(lambda s: schema.machine_limits(s, machine))
        self.panel.load(process, item.settings)
        column.addWidget(self.panel, 1)
        column.addWidget(button("Follow the plate in everything", self.panel.reset_all))
        column.addWidget(_buttons(self, "Apply"))

    def values(self) -> dict[str, str]:
        return self.panel.overrides()


class CutDialog(QDialog):
    """A plane across one object. `plane` gives its corners for the view."""

    def __init__(self, item: scene.PlateObject, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Cut {item.name}")
        self.setMinimumWidth(380)
        self.item = item
        form = QFormLayout(self)
        self.axis = combo(("At a height (Z)", "Left and right (X)", "Front and back (Y)"))
        self.distance = QDoubleSpinBox(suffix=" mm", decimals=2)
        self.distance.setKeyboardTracking(True)
        self.keep = combo()
        form.addRow("Cut", self.axis)
        form.addRow("Distance", self.distance)
        form.addRow("Keep", self.keep)
        form.addRow(hint(
            "Distance is from the object's bottom, left or front. Both parts are closed. "
            "Undo brings the object back."
        ))
        self.buttons = _buttons(self, "Cut")
        form.addRow(self.buttons)
        self.axis.currentIndexChanged.connect(lambda _: self._axis_changed())
        self._axis_changed()

    def chosen_axis(self) -> int:
        return (2, 0, 1)[self.axis.currentIndex()]

    def _axis_changed(self) -> None:
        axis = self.chosen_axis()
        size = self.item.size[axis]
        self.distance.setRange(min(0.1, size / 2), max(size - 0.1, size / 2))
        self.distance.setValue(size / 2)
        low, high = cut.NAMES[axis]
        self.keep.clear()
        self.keep.addItem("Both parts", cut.BOTH)
        self.keep.addItem(f"Only the {low} part", cut.LOW)
        self.keep.addItem(f"Only the {high} part", cut.HIGH)

    def values(self) -> tuple[int, float, str]:
        return self.chosen_axis(), self.distance.value(), self.keep.currentData()

    def plane(self) -> list[tuple[float, float, float]]:
        """The corners of the cut plane, a little beyond the object."""
        box = self.item.bounds()
        low = [box.x0 - 3, box.y0 - 3, 0.0]
        high = [box.x1 + 3, box.y1 + 3, self.item.size[2] + 3]
        axis = self.chosen_axis()
        at = (box.x0, box.y0, 0.0)[axis] + self.distance.value()
        u, v = [a for a in range(3) if a != axis]
        corners = []
        for first, second in ((low, low), (high, low), (high, high), (low, high)):
            point = [at, at, at]
            point[u], point[v] = first[u], second[v]
            corners.append(tuple(point))
        return corners
