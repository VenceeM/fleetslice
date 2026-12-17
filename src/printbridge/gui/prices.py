"""Editing the prices behind the cost estimate."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QWidget

from printbridge.costs import Prices
from printbridge.gui.widgets import hint


class PriceDialog(QDialog):
    def __init__(self, prices: Prices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Prices")
        self.setMinimumWidth(320)
        form = QFormLayout(self)

        def box(value: float, high: float, decimals: int = 2) -> QDoubleSpinBox:
            spin = QDoubleSpinBox()
            spin.setDecimals(decimals)
            spin.setRange(0, high)
            spin.setValue(value)
            return spin

        self.per_kg = []
        for index in range(4):
            value = prices.per_kg[min(index, len(prices.per_kg) - 1)]
            self.per_kg.append(box(value, 100000))
            form.addRow(f"Toolhead {index + 1} filament, per kg", self.per_kg[-1])
        self.per_kwh = box(prices.per_kwh, 10000, 3)
        form.addRow("Electricity, per kWh", self.per_kwh)
        self.watts = box(prices.watts, 5000, 0)
        form.addRow("Average power draw, W", self.watts)
        form.addRow(hint("Use any one currency. The power draw is your own assumption."))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def prices(self) -> Prices:
        return Prices(
            tuple(spin.value() for spin in self.per_kg), self.per_kwh.value(), self.watts.value()
        )
