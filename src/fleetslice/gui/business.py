"""The Business window: orders, quotes and name batches."""

import datetime
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fleetslice import batch, mesh, orders, quoting, scene
from fleetslice.gui.widgets import button, combo, hint, scrolling

_PROBLEMS = (orders.OrderError, batch.BatchError, mesh.MeshError, ValueError, OSError)


def _number(value: float, high: float = 1e7, decimals: int = 2, suffix: str = "") -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(decimals)
    box.setRange(0, high)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def _row(*widgets: QWidget) -> QHBoxLayout:
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch()
    return layout


class OrderDialog(QDialog):
    def __init__(self, order: orders.Order, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.order = order
        self.setWindowTitle(f"Order {order.number}" if order.id else "New order")
        self.setMinimumWidth(460)
        form = QFormLayout(self)
        self.customer = QLineEdit(order.customer)
        self.contact = QLineEdit(order.contact, placeholderText="phone, page or address")
        self.item = QLineEdit(order.item, placeholderText="such as Phone stand with name")
        self.quantity, self.printed = QSpinBox(), QSpinBox()
        for box, value in ((self.quantity, order.quantity), (self.printed, order.printed)):
            box.setRange(0, 100_000)
            box.setValue(value)
        self.total = _number(order.total)
        self.paid = _number(order.paid)
        self.due = QLineEdit(order.due, placeholderText="YYYY-MM-DD")
        self.status = combo(orders.STATUSES)
        self.status.setCurrentText(order.status)
        self.names = QPlainTextEdit(order.names)
        self.names.setPlaceholderText("Color: purple\nMaria\nJo - yellow, black x2")
        self.notes = QLineEdit(order.notes)
        for label, widget in (
            ("Customer", self.customer), ("Contact", self.contact), ("Item", self.item),
            ("Quantity", self.quantity), ("Printed so far", self.printed),
            ("Total price", self.total), ("Paid", self.paid), ("Due date", self.due),
            ("Status", self.status), ("Names (optional)", self.names), ("Notes", self.notes),
        ):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def value(self) -> orders.Order:
        return replace(
            self.order, customer=self.customer.text().strip(), contact=self.contact.text(),
            item=self.item.text().strip(), quantity=self.quantity.value(),
            printed=self.printed.value(), total=self.total.value(), paid=self.paid.value(),
            due=self.due.text().strip(), status=self.status.currentText(),
            names=self.names.toPlainText(), notes=self.notes.text(),
        )


class OrdersTab(QWidget):
    HEADINGS = ("#", "Customer", "Item", "Printed", "Due", "Status", "Total", "Balance")

    def __init__(self, book: orders.Book, use_names: Callable[[str], None]) -> None:
        super().__init__()
        self.book, self.use_names = book, use_names
        self.shown: list[orders.Order] = []
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, len(self.HEADINGS))
        self.table.setHorizontalHeaderLabels(self.HEADINGS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        for column in (1, 2):
            header = self.table.horizontalHeader()
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self.edit)
        layout.addWidget(self.table)
        self.summary = hint()
        layout.addWidget(self.summary)
        layout.addLayout(_row(
            button("New order…", self.new, "primary"), button("Edit…", self.edit),
            button("Delete", self.delete), button("Make name plates", self.plates),
            button("Export CSV…", self.export),
        ))
        self.refresh()

    def refresh(self) -> None:
        self.shown = self.book.orders()
        currency = self.book.rates().currency
        self.table.setRowCount(len(self.shown))
        for row, order in enumerate(self.shown):
            cells = (
                str(order.number), order.customer, order.item,
                f"{order.printed}/{order.quantity}", order.due, order.status,
                f"{currency}{order.total:,.2f}", f"{currency}{order.balance:,.2f}",
            )
            for column, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if order.overdue() and column == 4:
                    cell.setForeground(QColor("#e5484d"))
                    cell.setToolTip("Overdue")
                self.table.setItem(row, column, cell)
        live = [o for o in self.shown if o.status != "cancelled"]
        self.summary.setText(
            f"{sum(o.status not in ('delivered', 'cancelled') for o in self.shown)} open · "
            f"{sum(o.overdue() for o in self.shown)} overdue · "
            f"collected {currency}{sum(o.paid for o in live):,.2f} · "
            f"still to collect {currency}{sum(max(0, o.balance) for o in live):,.2f}"
        )

    def selected(self) -> orders.Order | None:
        rows = self.table.selectionModel().selectedRows()
        return self.shown[rows[0].row()] if rows else None

    def new(self, order: orders.Order | None = None) -> None:
        self._ask(order or orders.Order())

    def edit(self, *_) -> None:
        if order := self.selected():
            self._ask(order)

    def _ask(self, order: orders.Order) -> None:
        dialog = OrderDialog(order, self)
        while dialog.exec():
            try:
                self.book.save(dialog.value())
                break
            except _PROBLEMS as error:
                QMessageBox.warning(self, "Order", str(error))
        self.refresh()

    def delete(self) -> None:
        order = self.selected()
        if order and QMessageBox.question(
            self, "Delete order", f"Delete order {order.number} for {order.customer}?"
        ) == QMessageBox.StandardButton.Yes:
            self.book.remove(order.id)
            self.refresh()

    def plates(self) -> None:
        order = self.selected()
        if order and order.names.strip():
            self.use_names(order.names)
        else:
            QMessageBox.information(self, "Name plates", "Pick an order that has names.")

    def export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export orders", "orders.csv", "CSV (*.csv)")
        if path:
            try:
                orders.export_csv(self.shown, Path(path))
            except OSError as error:
                QMessageBox.warning(self, "Export", str(error))


class QuoteTab(QWidget):
    RATES = (
        ("per_kg", "Filament, per kg"), ("per_kwh", "Electricity, per kWh"),
        ("watts", "Average power, W"), ("machine_per_hour", "Printer wear, per hour"),
        ("labor_per_hour", "Your labor, per hour"), ("setup_minutes", "Setup minutes per order"),
        ("minutes_per_item", "Finishing minutes per item"),
        ("failure_percent", "Failed print allowance, %"), ("markup_percent", "Markup, %"),
        ("minimum_price", "Minimum order price"), ("round_to", "Round item price up to"),
    )

    def __init__(
        self,
        book: orders.Book,
        figures: Callable[[Callable], None],
        order: Callable[[orders.Order], None],
    ) -> None:
        super().__init__()
        self.book, self.figures, self.order = book, figures, order
        rates = book.rates()
        outer = QHBoxLayout(self)
        form = QFormLayout()
        self.customer, self.item = QLineEdit(), QLineEdit()
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 100_000)
        self.grams = _number(0, decimals=1, suffix=" g")
        self.hours = _number(0, suffix=" h")
        for label, widget in (
            ("Customer", self.customer), ("Item", self.item), ("Quantity", self.quantity),
            ("Filament for all of them", self.grams), ("Print time for all of them", self.hours),
        ):
            form.addRow(label, widget)
        self.from_plates = button("Get grams and time from all plates", self.add_sliced)
        form.addRow(self.from_plates)
        self.breakdown = hint()
        form.addRow(self.breakdown)
        self.result = QLabel()
        self.result.setTextFormat(Qt.TextFormat.RichText)
        form.addRow(self.result)
        form.addRow(_row(button("Save quote as PDF…", self.save_pdf),
                         button("Make this an order…", self.make_order, "primary")))
        outer.addLayout(form, 1)

        side = QWidget()
        settings = QFormLayout(side)
        settings.addRow(hint("Your rates. The starting numbers are examples; set your own."))
        self.business = QLineEdit(rates.business)
        self.currency = QLineEdit(rates.currency)
        settings.addRow("Business name", self.business)
        settings.addRow("Currency", self.currency)
        self.rates = {}
        for key, label in self.RATES:
            self.rates[key] = _number(getattr(rates, key))
            settings.addRow(label, self.rates[key])
            self.rates[key].valueChanged.connect(self.save_rates)
        self.business.editingFinished.connect(self.save_rates)
        self.currency.editingFinished.connect(self.save_rates)
        outer.addWidget(scrolling(side), 1)
        for box in (self.quantity, self.grams, self.hours):
            box.valueChanged.connect(self.recalculate)
        self.recalculate()

    def current_rates(self) -> quoting.Rates:
        return quoting.Rates(
            currency=self.currency.text(), business=self.business.text(),
            **{key: box.value() for key, box in self.rates.items()},
        )

    def save_rates(self, *_) -> None:
        self.book.set_rates(self.current_rates())
        self.recalculate()

    def quote(self) -> quoting.Quote:
        return quoting.price(self.quantity.value(), self.grams.value(), self.hours.value(),
                             self.current_rates())

    def recalculate(self, *_) -> None:
        quote, money = self.quote(), self.current_rates().currency
        rows = (("Filament", quote.filament), ("Electricity", quote.electricity),
                ("Printer wear", quote.machine), ("Failed prints", quote.failures),
                ("Labor", quote.labor), ("Your cost", quote.cost), ("Profit", quote.profit))
        text = "".join(f"<tr><td>{n}</td><td align='right'>{money}{v:,.2f}</td></tr>"
                       for n, v in rows)
        self.result.setText(
            f"<table cellpadding='2'>{text}</table><h2>Charge {money}{quote.total:,.2f}</h2>"
            f"{money}{quote.unit_price:,.2f} each"
        )

    def add_sliced(self) -> None:
        self.from_plates.setEnabled(False)
        self.breakdown.setText("Slicing the plates that need it…")
        self.figures(self.use_figures)

    def use_figures(self, figures: list[tuple[int, float, float]], problem: str) -> None:
        """Totals replace what was there, so asking twice does not count twice."""
        self.from_plates.setEnabled(True)
        if problem:
            self.breakdown.setText(f"Not added. {problem}")
            return
        self.grams.setValue(sum(grams for _, grams, _ in figures))
        self.hours.setValue(sum(hours for _, _, hours in figures))
        self.breakdown.setText("\n".join(
            f"Plate {number}: {grams:,.1f} g, {hours:,.2f} h" for number, grams, hours in figures
        ))

    def save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save quote", "quote.pdf", "PDF (*.pdf)")
        if path:
            self.write_pdf(Path(path))

    def write_pdf(self, path: Path) -> None:
        document = QTextDocument()
        document.setDefaultFont(QFont("sans-serif", 11))
        document.setHtml(quoting.customer_html(
            self.quote(), self.current_rates(), self.customer.text(), self.item.text(),
            datetime.date.today().isoformat(),
        ))
        writer = QPdfWriter(str(path))
        writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        document.print_(writer)

    def make_order(self) -> None:
        self.order(orders.Order(
            customer=self.customer.text(), item=self.item.text(),
            quantity=self.quantity.value(), total=self.quote().total,
        ))


class BatchTab(QWidget):
    def __init__(
        self,
        bed: Callable[[], scene.Bed],
        show_plates: Callable[[list, int], None],
    ) -> None:
        super().__init__()
        self.bed, self.show_plates = bed, show_plates
        self.model: Path | None = None
        self.made: list[batch.BatchPlate] = []
        outer = QHBoxLayout(self)
        form = QFormLayout()
        self.model_label = hint("No model chosen")
        form.addRow(button("Choose model (STL, OBJ, 3MF)…", self.choose), self.model_label)
        self.names = QPlainTextEdit()
        self.names.setPlaceholderText("Color: purple\n1) Maria\n2) Jo\nBen - yellow, black x2")
        form.addRow("Names", self.names)
        self.font = QFontComboBox()
        form.addRow("Font", self.font)
        self.bold, self.italic = QCheckBox("Bold"), QCheckBox("Italic")
        self.bold.setChecked(True)
        form.addRow("", self.bold)
        form.addRow("", self.italic)
        self.height = _number(1.0, 5, suffix=" mm")
        self.weight = _number(0.0, 1, suffix=" mm")
        self.size = _number(100, 100, 0, " %")
        form.addRow("Lettering height", self.height)
        form.addRow("Thicken strokes by", self.weight)
        form.addRow("Size (of what fits)", self.size)
        outer.addLayout(form, 1)
        side = QVBoxLayout()
        side.addWidget(hint(
            "Names go on the model's flat top face, sized for the printer selected in the main "
            "window. Each piece colour gets its own plate."
        ))
        side.addWidget(button("Make plates", self.make, "primary"))
        self.list = QListWidget()
        self.list.doubleClicked.connect(self.open_selected)
        side.addWidget(self.list)
        self.report = hint()
        side.addWidget(self.report)
        side.addLayout(_row(button("Open in main window", self.open_selected),
                            button("Save all plates…", self.save)))
        outer.addLayout(side, 1)

    def choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Model to personalise", "", "Models (*.stl *.obj *.3mf)"
        )
        if path:
            self.model = Path(path)
            self.model_label.setText(self.model.name)

    def style_chosen(self) -> batch.Style:
        return batch.Style(
            font=self.font.currentFont().family(), bold=self.bold.isChecked(),
            italic=self.italic.isChecked(), height=self.height.value(),
            weight=self.weight.value(), size=self.size.value(),
        )

    def make(self) -> None:
        self.made = []
        self.list.clear()
        try:
            if not self.model:
                raise batch.BatchError("choose a model first")
            parts = mesh.load(self.model)
            if len(parts) != 1:
                raise batch.BatchError("choose a file that holds one object")
            self.made, warnings = batch.build(
                parts[0].triangles, batch.parse(self.names.toPlainText()),
                self.style_chosen(), self.bed(),
            )
        except _PROBLEMS as error:
            self.report.setText(str(error))
            return
        guide = batch.load_guide(self.made, self.made[0].plate.bed.toolheads)
        self.list.addItems(guide.splitlines())
        self.list.setCurrentRow(0)
        self.report.setText("\n".join(warnings) or "Ready. Check each plate before printing.")

    def open_selected(self, *_) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.made):
            self.show_plates([made.plate for made in self.made], row)

    def save(self) -> None:
        if not self.made:
            self.report.setText("Make the plates first.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Folder for the plates")
        if folder:
            target = Path(folder) / f"names_{datetime.datetime.now():%Y-%m-%d_%H%M%S}"
            try:
                batch.save(self.made, target)
            except _PROBLEMS as error:
                self.report.setText(str(error))
            else:
                self.report.setText(f"Saved in {target}")


class BusinessWindow(QDialog):
    def __init__(
        self,
        book: orders.Book,
        bed: Callable[[], scene.Bed],
        figures: Callable[[Callable], None],
        show_plates: Callable[[list, int], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Business")
        self.resize(920, 620)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.batch = BatchTab(bed, show_plates)
        self.orders = OrdersTab(book, self._names)
        self.quote = QuoteTab(book, figures, self._order)
        self.tabs.addTab(self.orders, "Orders")
        self.tabs.addTab(self.quote, "Quote")
        self.tabs.addTab(self.batch, "Name batch")
        layout.addWidget(self.tabs)

    def _names(self, names: str) -> None:
        self.batch.names.setPlainText(names)
        self.tabs.setCurrentWidget(self.batch)

    def _order(self, order: orders.Order) -> None:
        self.tabs.setCurrentWidget(self.orders)
        self.orders.new(order)
