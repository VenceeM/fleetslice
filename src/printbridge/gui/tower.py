"""The temperature tower dialog."""

from collections.abc import Callable

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QSpinBox, QWidget

from printbridge import calibration
from printbridge.gui.widgets import combo, hint


class TowerDialog(QDialog):
    def __init__(
        self,
        filaments: list[str],
        temperature_range: Callable[[int], tuple[int, int]],
        parent: QWidget | None = None,
    ) -> None:
        """temperature_range gives the hottest and coolest for a toolhead counting from 1."""
        super().__init__(parent)
        self.setWindowTitle("Temperature tower")
        self.setMinimumWidth(380)
        self.temperature_range = temperature_range
        form = QFormLayout(self)
        self.toolhead = combo(tuple(f"{n}: {name}" for n, name in enumerate(filaments, 1)))
        form.addRow("Toolhead", self.toolhead)
        limits = {"minimum": calibration.COOLEST, "maximum": calibration.HOTTEST}
        self.start = QSpinBox(**limits, suffix=" °C")
        self.stop = QSpinBox(**limits, suffix=" °C")
        self.step = QSpinBox(minimum=1, maximum=50, suffix=" °C", value=5)
        form.addRow("Bottom level", self.start)
        form.addRow("Top level", self.stop)
        form.addRow("Step", self.step)
        self.summary = hint()
        form.addRow(self.summary)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Slice tower")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.toolhead.currentIndexChanged.connect(lambda _: self._defaults())
        for box in (self.start, self.stop, self.step):
            box.valueChanged.connect(lambda _: self._describe())
        self._defaults()

    def _defaults(self) -> None:
        high, low = self.temperature_range(self.head())
        self.start.setValue(high)
        self.stop.setValue(low)
        self._describe()

    def _describe(self) -> None:
        values = self.values()
        height = len(values) * calibration.LEVEL_HEIGHT
        fits = len(values) <= 25
        self.summary.setText(
            f"{len(values)} levels, {height:.0f} mm tall: {values[0]} to {values[-1]} °C."
            + ("" if fits else " Too tall; use a larger step.")
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(fits)

    def head(self) -> int:
        return self.toolhead.currentIndex() + 1

    def values(self) -> list[int]:
        return calibration.temperatures(self.start.value(), self.stop.value(), self.step.value())
