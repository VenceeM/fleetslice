"""The preview's right-hand panel and layer slider."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from printbridge import costs, presets
from printbridge.gui import colouring, theme
from printbridge.gui.prices import PriceDialog
from printbridge.gui.range_slider import RangeSlider
from printbridge.gui.slicing import Result
from printbridge.gui.viewport import Viewport
from printbridge.gui.widgets import button, clear_layout, combo, heading, hint, scrolling


def duration(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} m {seconds} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} m"


class Preview(QWidget):
    """Holds the panel; `slider_column` is placed beside the 3D view."""

    def __init__(self, view: Viewport) -> None:
        super().__init__()
        self.view = view
        self.result: Result | None = None
        self.colours: colouring.Colouring | None = None
        self.hidden_labels: set[str] = set()
        self.prices = presets.load_prices()
        self.setFixedWidth(280)

        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(8, 8, 8, 8)
        column.addWidget(heading("Colour by"))
        self.mode = combo()
        for key, text in colouring.MODES.items():
            self.mode.addItem(text, key)
        self.mode.currentIndexChanged.connect(lambda _: self._recolour())
        column.addWidget(self.mode)
        self.legend = QVBoxLayout()
        self.legend.setSpacing(2)
        column.addLayout(self.legend)
        column.addWidget(heading("Layer"))
        self.layer_info = QLabel()
        self.layer_info.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.layer_info)
        self.single = QCheckBox("Show one layer only")
        self.single.toggled.connect(lambda _: self._draw())
        column.addWidget(self.single)
        column.addWidget(heading("Print"))
        self.file_name = hint()
        column.addWidget(self.file_name)
        self.totals = QGridLayout()
        column.addLayout(self.totals)
        column.addWidget(hint("Time, weight and cost are estimates."))
        column.addWidget(button("Edit prices…", self._edit_prices))
        column.addStretch()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolling(content))

        self.slider = RangeSlider()
        self.slider.changed.connect(lambda *_: self._draw())
        self.slider_column = QWidget()
        side = QVBoxLayout(self.slider_column)
        side.setContentsMargins(4, 8, 4, 8)
        self.top_label = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.bottom_label = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.top_label)
        side.addWidget(self.slider, 1, Qt.AlignmentFlag.AlignHCenter)
        side.addWidget(self.bottom_label)
        self.slider_column.setFixedWidth(52)

    def set_result(self, result: Result | None) -> None:
        self.result = result
        self.colours = None
        self.hidden_labels = set()
        self.view.clear_toolpaths()
        if result:
            self.file_name.setText(result.name)
            # Before drawing: the slider may still hold the layers of a taller print.
            self.slider.reset(len(result.paths.layer_ends))
            self._recolour()
            self._show_totals()

    def _recolour(self) -> None:
        if not self.result:
            return
        self.hidden_labels = set()
        self.colours = colouring.colour(
            self.result.paths, self.mode.currentData(), self.result.filaments
        )
        self._show_legend()
        self._draw()

    def _show_legend(self) -> None:
        clear_layout(self.legend)
        if self.colours.speed_range:
            low, high = self.colours.speed_range
            stops = ", ".join(
                f"stop:{i / (len(theme.SPEED_RAMP) - 1):.2f} {c}"
                for i, c in enumerate(theme.SPEED_RAMP)
            )
            bar = QLabel()
            bar.setFixedHeight(12)
            bar.setStyleSheet(f"background: qlineargradient(x1:0, x2:1, {stops});")
            self.legend.addWidget(bar)
            row = QHBoxLayout()
            row.addWidget(QLabel(f"{low:.0f} mm/s"))
            row.addStretch()
            row.addWidget(QLabel(f"{high:.0f} mm/s"))
            self.legend.addLayout(row)
            self.legend.addWidget(hint("Commanded speed, before acceleration limits."))
            return
        for label, colour in zip(self.colours.labels, self.colours.swatches, strict=True):
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            mark = QLabel()
            mark.setFixedSize(14, 14)
            mark.setStyleSheet(f"background: {colour}; border-radius: 3px;")
            row.addWidget(mark)
            box = QCheckBox(label)
            box.setChecked(True)
            box.toggled.connect(lambda on, name=label: self._toggle(name, on))
            row.addWidget(box, 1)
            self.legend.addWidget(line)

    def _toggle(self, label: str, shown: bool) -> None:
        (self.hidden_labels.discard if shown else self.hidden_labels.add)(label)
        self._draw()

    def _draw(self) -> None:
        if not (self.result and self.colours):
            return
        paths = self.result.paths
        count = len(paths.layer_ends)
        low, high = self.slider.low, self.slider.high
        single = self.single.isChecked()
        start, end = paths.segment_range(high if single else low, high)
        indices = colouring.visible(self.colours, self.hidden_labels, start, end)
        points = paths.points.reshape(-1, 2, 3)[indices].reshape(-1, 3)
        self.view.show_toolpaths(points, self.colours.segments[indices].repeat(2, axis=0))
        self.top_label.setText(str(high))
        self.bottom_label.setText("" if single else str(low))
        if not count:
            self.layer_info.setText("No printed layers.")
            return
        lines = [
            f"Layer {high} of {count}" if single or low == 1 else f"Layers {low}–{high} of {count}",
            f"Height {paths.layer_z[high - 1]:.2f} mm (layer {paths.layer_heights[high - 1]:.2f})",
        ]
        if paths.layer_times is not None:
            lines.append(f"This layer: about {duration(paths.layer_times[high - 1])} (estimate)")
        self.layer_info.setText("\n".join(lines))

    def _show_totals(self) -> None:
        clear_layout(self.totals)
        paths = self.result.paths
        cost = costs.estimate(paths.tool_grams, paths.time_seconds, self.prices)
        rows: list[tuple[str, str, str]] = [
            ("Time", paths.time or "unknown", ""),
            ("Tool changes", str(paths.tool_changes), ""),
        ]
        for index, grams in enumerate(paths.tool_grams):
            if grams > 0:
                price = f"{cost.filament[index]:.2f}"
                rows.append((f"Toolhead {index + 1}", f"{grams:.1f} g", price))
        total = f"{paths.grams:.1f} g" if paths.grams is not None else "unknown"
        rows.append(("Filament", total, f"{sum(cost.filament):.2f}"))
        rows.append(("Electricity", f"{cost.kwh:.2f} kWh", f"{cost.electricity:.2f}"))
        rows.append(("Total cost", "", f"{cost.total:.2f}"))
        for row, texts in enumerate(rows):
            for column, text in enumerate(texts):
                label = QLabel(text)
                if column == 2:
                    label.setAlignment(Qt.AlignmentFlag.AlignRight)
                if row == len(rows) - 1:
                    label.setStyleSheet("font-weight: 600;")
                self.totals.addWidget(label, row, column)

    def _edit_prices(self) -> None:
        dialog = PriceDialog(self.prices, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.prices = dialog.prices()
        try:
            presets.save_prices(self.prices)
        except OSError as error:
            QMessageBox.warning(self, "Prices", str(error))
        if self.result:
            self._show_totals()
