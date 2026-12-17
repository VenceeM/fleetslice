"""What has been printed: totals from the print records."""

import time
from collections.abc import Sequence

from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget

from fleetslice import history, inventory, presets
from fleetslice.gui.widgets import combo, heading, hint

_PERIODS = (("All time", 0), ("Last 30 days", 30), ("Last 7 days", 7))


class StatisticsPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.records: Sequence[inventory.Record] = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(4, 8, 4, 4)
        column.addWidget(heading("Print statistics"))
        self.period = combo(tuple(name for name, _ in _PERIODS))
        self.printer = combo(("All printers",))
        column.addWidget(self.period)
        column.addWidget(self.printer)
        self.empty = hint("Nothing to count yet. Prints that the queue finishes appear here.")
        column.addWidget(self.empty)
        self.figures = QWidget()
        form = QFormLayout(self.figures)
        form.setContentsMargins(0, 6, 0, 0)
        self.values = {}
        for key, label in (
            ("done", "Printed"), ("failed", "Failed"), ("cancelled", "Cancelled"),
            ("rate", "Success rate"), ("hours", "Printing time"), ("grams", "Filament used"),
            ("materials", "By material"), ("cost", "Cost"),
        ):
            self.values[key] = QLabel()
            self.values[key].setWordWrap(True)
            form.addRow(label, self.values[key])
        column.addWidget(self.figures)
        column.addWidget(hint(
            "Weights and times are estimates. Cost is filament of successful prints plus "
            "electricity, in the currency of the prices you entered in Preview."
        ))
        column.addStretch()
        self.period.currentIndexChanged.connect(lambda _: self.refresh())
        self.printer.currentIndexChanged.connect(lambda _: self.refresh())
        self.refresh()

    def show_records(self, records: Sequence[inventory.Record]) -> None:
        self.records = records
        names = ["All printers", *sorted({record.printer for record in records})]
        if names != [self.printer.itemText(i) for i in range(self.printer.count())]:
            chosen = self.printer.currentText()
            self.printer.blockSignals(True)
            self.printer.clear()
            self.printer.addItems(names)
            if chosen in names:
                self.printer.setCurrentText(chosen)
            self.printer.blockSignals(False)
        self.refresh()

    def refresh(self) -> None:
        days = _PERIODS[self.period.currentIndex()][1]
        found = history.summarize(
            self.records,
            presets.load_prices(),
            since=time.time() - days * 86400 if days else 0.0,
            printer=self.printer.currentText() if self.printer.currentIndex() > 0 else None,
        )
        counted = found.done + found.failed + found.cancelled
        self.empty.setVisible(not counted)
        self.figures.setVisible(bool(counted))
        rate = found.success_rate
        materials = sorted(found.grams_by_material.items(), key=lambda pair: -pair[1])
        for key, text in (
            ("done", str(found.done)),
            ("failed", str(found.failed)),
            ("cancelled", str(found.cancelled)),
            ("rate", "–" if rate is None else f"{rate:.0%}"),
            ("hours", f"{found.hours:.1f} h"),
            ("grams", f"{found.grams:.0f} g"),
            ("materials", ", ".join(f"{name or 'unknown'} {grams:.0f} g"
                                    for name, grams in materials) or "–"),
            ("cost", f"{found.cost:.2f}"),
        ):
            self.values[key].setText(text)
